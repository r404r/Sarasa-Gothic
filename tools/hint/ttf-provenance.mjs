import { execFileSync, spawnSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { createReadStream } from "node:fs";
import {
	lstat,
	mkdir,
	open,
	readdir,
	readFile,
	readlink,
	realpath,
	rename,
	rm,
	writeFile,
} from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

import which from "which";

import { verifyHintCompiler } from "./compiler.mjs";

const root = fileURLToPath(new URL("../../", import.meta.url));
const buildDir = ".build";
const receipt = ".build/.sarasa-cache-provenance.json";
const lock = ".build/.sarasa-ttf.lock";
const ttfDir = "out/TTF";
const manifest = "out/TTF/.sarasa-build-provenance.json";
const cacheExclusions = new Set([receipt, lock, manifest, "out/TTF-NF"]);
const sourceDirs = ["hcfg", "make", "sources", "tools/hint"];
const sourceFiles = [
	"config.json",
	"config.private.json",
	"package.json",
	"package-lock.json",
	"verdafile.mjs",
];
const releaseInputs = [
	...sourceFiles,
	...sourceDirs,
	"check-env.mjs",
	"LICENSE",
	"tools/nerd",
	"tools/release",
];
const fullCommit = /^[0-9a-f]{40}$/;

async function optional(operation) {
	try {
		return await operation();
	} catch (error) {
		if (error.code !== "ENOENT") throw error;
		return null;
	}
}

async function fileDigest(file, digest = createHash("sha256")) {
	for await (const chunk of createReadStream(file)) digest.update(chunk);
	return digest.digest("hex");
}

function git(...args) {
	return execFileSync("git", ["--no-replace-objects", ...args], { cwd: root, encoding: "utf8" });
}

async function checkoutCandidate() {
	const checkout = await optional(() => lstat(path.join(root, ".git")));
	if (!checkout) return null;
	if (
		git("rev-parse", "--is-inside-work-tree").trim() !== "true" ||
		(await realpath(git("rev-parse", "--show-toplevel").trim())) !== (await realpath(root))
	) {
		throw new Error("Expected a Git worktree rooted at this checkout");
	}
	const candidate = git("rev-parse", "--verify", "HEAD^{commit}").trim();
	if (!fullCommit.test(candidate)) throw new Error("Expected a full GitHub commit SHA");
	return candidate;
}

async function verifyReleaseCandidate(target) {
	const candidate = await checkoutCandidate();
	if (!candidate) throw new Error("Publishing requires a Git worktree and a full candidate SHA");
	if (target === "HEAD") {
		target = candidate;
	} else if (target && !fullCommit.test(target)) {
		const ref = git(
			"rev-parse",
			"--verify",
			"--symbolic-full-name",
			"--end-of-options",
			target,
		).trim();
		if (!ref.startsWith("refs/")) throw new Error(`Expected an unambiguous Git ref: ${target}`);
		target = git("rev-parse", "--verify", "--end-of-options", `${ref}^{commit}`).trim();
	}
	if (target && target !== candidate)
		throw new Error(`Release target does not match candidate ${candidate}`);

	const committed = new Map();
	for (const entry of git("ls-tree", "-r", "-z", candidate, "--", ...releaseInputs).split("\0")) {
		if (!entry) continue;
		const tab = entry.indexOf("\t");
		const [mode, type, oid] = entry.slice(0, tab).split(" ");
		if (type !== "blob" || !["100644", "100755"].includes(mode)) {
			throw new Error(`Unsupported committed release input: ${entry.slice(tab + 1)}`);
		}
		committed.set(entry.slice(tab + 1), { mode, oid });
	}
	// Include ignored files, such as an uncommitted config.private.json.
	for (const file of git("ls-files", "-z", "--cached", "--others", "--", ...releaseInputs).split(
		"\0",
	)) {
		if (file && !committed.has(file))
			throw new Error(`Release input is absent from ${candidate}: ${file}`);
	}
	// Compare raw worktree bytes. Index flags and clean filters can hide differences from git status.
	for (const [file, { mode, oid }] of committed) {
		const absolute = path.join(root, file);
		const stats = await optional(() => lstat(absolute));
		if (!stats?.isFile() || Boolean(stats.mode & 0o100) !== (mode === "100755")) {
			throw new Error(`Release input differs from ${candidate}: ${file}`);
		}
		const digest = createHash("sha1").update(`blob ${stats.size}\0`);
		if ((await fileDigest(absolute, digest)) !== oid) {
			throw new Error(`Release input differs from ${candidate}: ${file}`);
		}
	}
	return candidate;
}

async function treeDigest(paths, exclusions = new Set(), dependencyLinks = false) {
	const digest = createHash("sha256");
	async function visit(relative, required) {
		if (exclusions.has(relative)) return;
		const file = path.join(root, relative);
		const stats = await optional(() => lstat(file));
		if (!stats && !required) return;
		if (stats?.isDirectory()) {
			digest.update(JSON.stringify([relative, "directory"]));
			for (const name of (await readdir(file)).sort())
				await visit(`${relative}/${name}`, true);
		} else if (stats?.isFile()) {
			digest.update(JSON.stringify([relative, await fileDigest(file)]));
		} else if (dependencyLinks && stats?.isSymbolicLink()) {
			const target = await realpath(file);
			if (!target.startsWith(path.join(root, "node_modules") + path.sep)) {
				throw new Error(`Unexpected linked npm dependency: ${relative}`);
			}
			digest.update(JSON.stringify([relative, await readlink(file)]));
		} else {
			throw new Error(`Expected a regular build file or directory: ${relative}`);
		}
	}
	for (const relative of paths) await visit(relative, false);
	return digest.digest("hex");
}

async function snapshotInputs() {
	const compiler = verifyHintCompiler();
	const candidate = await checkoutCandidate();
	const tools = {};
	for (const name of ["node", "ttfautohint", "otc2otf", "otf2ttf"]) {
		// Resolve actual tools without recording npm's process-specific PATH prefix.
		const resolved = await realpath(await which(name));
		tools[name] = [resolved, await fileDigest(resolved)];
	}
	const environment = {};
	for (const key of Object.keys(process.env).sort()) {
		if (
			/^(LC_.*|PYTHON.*|DYLD_.*|LD_LIBRARY_PATH|LANG|TZ|SOURCE_DATE_EPOCH|NODE_OPTIONS|NODE_PATH|AFDKO_WRAPPER_MODE|TTFAUTOHINT_PATH|SEVEN_ZIP_PATH)$/.test(
				key,
			)
		) {
			environment[key] = process.env[key];
		}
	}
	return {
		candidate,
		sources: await treeDigest([...sourceFiles, ...sourceDirs]),
		dependencies: await treeDigest(["node_modules"], new Set(), true),
		compiler: compiler.patched,
		node: process.version,
		environment,
		tools,
	};
}

async function ttfDigests() {
	const names = await optional(() => readdir(path.join(root, ttfDir)));
	const hashes = {};
	for (const name of (names || []).filter(name => name.endsWith(".ttf")).sort()) {
		hashes[name] = await fileDigest(path.join(root, ttfDir, name));
	}
	return hashes;
}

async function readRecord(relative) {
	const file = path.join(root, relative);
	const stats = await optional(() => lstat(file));
	if (!stats) return null;
	if (!stats.isFile()) throw new Error(`Invalid build provenance: ${relative}`);
	return readFile(file, "utf8");
}

function failReuse(reason) {
	throw new Error(`TTF build provenance: ${reason}. Use a fresh build directory.`);
}

function buildState() {
	return treeDigest([buildDir, "out"], cacheExclusions);
}

async function verifyCache(inputs, release = false) {
	const saved = await readRecord(receipt);
	if (saved === null) {
		const intermediates = (await readdir(path.join(root, buildDir))).filter(
			name => name !== path.basename(lock),
		);
		const outputs = await optional(() => readdir(path.join(root, "out")));
		if (release || intermediates.length || outputs?.length) {
			failReuse("existing build files have no verified cache provenance");
		}
		return;
	}
	const record = JSON.parse(saved);
	if (record.version !== 2 || JSON.stringify(record.inputs) !== JSON.stringify(inputs)) {
		failReuse("the recorded build inputs differ from the current inputs");
	}
	if (record.state !== (await buildState())) {
		failReuse("cached intermediates or output bytes differ from the recorded build state");
	}
	if (Object.keys(record.ttf).length || release) {
		if (
			!Object.keys(record.ttf).length ||
			(await readRecord(manifest)) !== saved ||
			JSON.stringify(record.ttf) !== JSON.stringify(await ttfDigests())
		) {
			failReuse("the TTF provenance is missing or differs from the cache record");
		}
	}
	return saved;
}

async function writeRecord(relative, bytes) {
	const file = path.join(root, relative);
	const temporary = `${file}.${randomUUID()}.tmp`;
	try {
		await writeFile(temporary, bytes, { flag: "wx" });
		await rename(temporary, file);
	} finally {
		await rm(temporary, { force: true });
	}
}

async function withBuildLock(action) {
	await mkdir(path.join(root, buildDir), { recursive: true });
	if (!(await lstat(path.join(root, buildDir))).isDirectory()) {
		failReuse("the intermediate build path is not a directory");
	}
	const file = path.join(root, lock);
	let handle;
	try {
		handle = await open(file, "wx");
	} catch (error) {
		if (error.code === "EEXIST") failReuse("the build directory is in use");
		throw error;
	}
	try {
		await handle.close();
		await action();
	} finally {
		await rm(file, { force: true });
	}
}

function runVerda(args) {
	const require = createRequire(import.meta.url);
	const verda = path.join(path.dirname(require.resolve("verda/package.json")), "bin/verda");
	const result = spawnSync(process.execPath, [verda, "-f", "verdafile.mjs", ...args], {
		cwd: root,
		stdio: "inherit",
	});
	if (result.error) throw result.error;
	return result.status ?? 1;
}

async function runBuild(args) {
	if (args.some(arg => arg === "--help" || arg === "-h")) {
		process.exitCode = runVerda(["--help"]);
		return;
	}
	if (args.some(arg => /^(--(?:cwd|rulePath)(?:=|$)|-[fr])/.test(arg))) {
		throw new Error("The provenance-aware build must use this checkout and its verdafile");
	}
	await withBuildLock(async () => {
		const before = await snapshotInputs();
		const previous = await verifyCache(before);
		const status = runVerda(args);
		if (status !== 0) {
			process.exitCode = status;
			return;
		}
		if (JSON.stringify(before) !== JSON.stringify(await snapshotInputs())) {
			throw new Error("TTF build inputs changed during the build");
		}
		// Verda has exited and flushed its journal. Seal intermediates and both TTF sets together.
		const record = {
			version: 2,
			inputs: before,
			state: await buildState(),
			ttf: await ttfDigests(),
		};
		const bytes = `${JSON.stringify(record, null, 2)}\n`;
		if (bytes !== previous) {
			if (Object.keys(record.ttf).length) await writeRecord(manifest, bytes);
			await writeRecord(receipt, bytes);
		}
	});
}

try {
	const mode = process.argv[2];
	if (mode === "--build") {
		await runBuild(process.argv.slice(3));
	} else if (mode === "--release-candidate") {
		console.log(await verifyReleaseCandidate(process.argv[3]));
	} else {
		await withBuildLock(async () => {
			const candidate =
				mode === "--publish" ? await verifyReleaseCandidate(process.argv[3]) : null;
			const current = await snapshotInputs();
			await verifyCache(current, true);
			if (candidate) {
				if (candidate !== current.candidate)
					throw new Error("The release candidate changed during verification");
				console.log(candidate);
			} else {
				console.log(
					`Verified TTF build provenance for ${current.candidate ?? "source archive"}, compiler ${current.compiler}`,
				);
			}
		});
	}
} catch (error) {
	console.error(error.message);
	process.exitCode = 1;
}
