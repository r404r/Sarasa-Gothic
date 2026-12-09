import { execFileSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { createReadStream } from "node:fs";
import {
	access,
	lstat,
	readdir,
	readFile,
	realpath,
	rename,
	rm,
	writeFile,
} from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import which from "which";

import { verifyHintCompiler } from "./compiler.mjs";

const root = fileURLToPath(new URL("../../", import.meta.url));
const out = path.join(root, "out/TTF");
const manifest = path.join(out, ".sarasa-build-provenance.json");

function git(...args) {
	return execFileSync("git", args, { cwd: root, encoding: "utf8" });
}

async function fileDigest(file) {
	if (!(await lstat(file)).isFile()) throw new Error(`Expected a regular file: ${file}`);
	const digest = createHash("sha256");
	for await (const chunk of createReadStream(file)) digest.update(chunk);
	return digest.digest("hex");
}

export async function snapshotTtfInputs() {
	const compiler = verifyHintCompiler();
	try {
		await access(path.join(root, ".git"));
	} catch (error) {
		if (error.code === "ENOENT") return null;
		throw error;
	}

	const candidate = git("rev-parse", "HEAD").trim();
	const files = git("ls-files", "-z").split("\0").filter(Boolean);
	// Verda also consumes this optional, normally untracked configuration.
	try {
		await access(path.join(root, "config.private.json"));
		files.push("config.private.json");
	} catch (error) {
		if (error.code !== "ENOENT") throw error;
	}
	const digest = createHash("sha256");
	for (const file of [...new Set(files)].sort()) {
		digest.update(JSON.stringify([file, await fileDigest(path.join(root, file))]));
	}
	const tools = {};
	for (const name of ["ttfautohint", "otc2otf", "otf2ttf"]) {
		const tool = await which(name);
		tools[name] = await fileDigest(await realpath(tool));
	}
	return {
		candidate,
		inputs: digest.digest("hex"),
		compiler: compiler.patched,
		node: process.version,
		sourceDateEpoch: process.env.SOURCE_DATE_EPOCH ?? null,
		tools,
	};
}

async function ttfDigests() {
	const files = (await readdir(out)).filter(name => name.endsWith(".ttf")).sort();
	if (!files.length) throw new Error("No hinted TTFs to attest");
	const hashes = {};
	for (const file of files) hashes[file] = await fileDigest(path.join(out, file));
	return hashes;
}

export async function recordTtfProvenance(before) {
	if (!before) return; // Source archives can build TTFs but cannot attest a Git candidate.
	const after = await snapshotTtfInputs();
	if (JSON.stringify(before) !== JSON.stringify(after)) {
		throw new Error("TTF build inputs changed during the build");
	}
	const record = { ...after, ttf: await ttfDigests() };
	const temporary = `${manifest}.${randomUUID()}.tmp`;
	try {
		await writeFile(temporary, `${JSON.stringify(record, null, 2)}\n`, { flag: "wx" });
		await rename(temporary, manifest);
	} catch (error) {
		await rm(temporary, { force: true });
		throw error;
	}
}

async function verifyTtfProvenance() {
	const current = await snapshotTtfInputs();
	let record;
	try {
		record = JSON.parse(await readFile(manifest, "utf8"));
	} catch (error) {
		throw new Error(`TTF build provenance unavailable: ${error.message}`);
	}
	if (
		!current ||
		JSON.stringify(record) !== JSON.stringify({ ...current, ttf: await ttfDigests() })
	) {
		throw new Error(
			"TTF build provenance does not match the current candidate, inputs, compiler and outputs",
		);
	}
	console.log(
		`Verified TTF build provenance for ${current.candidate}, compiler ${current.compiler}`,
	);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
	try {
		await verifyTtfProvenance();
	} catch (error) {
		console.error(error.message);
		process.exitCode = 1;
	}
}
