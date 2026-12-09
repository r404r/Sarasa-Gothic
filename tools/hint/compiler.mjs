import { createHash } from "node:crypto";
import {
	closeSync,
	openSync,
	readFileSync,
	realpathSync,
	renameSync,
	rmSync,
	statSync,
	writeFileSync,
} from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const requireFromRoot = createRequire(path.join(root, "package.json"));
const version = "0.50.0";
const cli = "@chlorophytum/cli";
const proc = "@chlorophytum/cli-proc";
const pinned = {
	[cli]: "sha512-Yt1q7dkfrTpYm7eTW6FqOAPRCCkHKkdPKqzLIceLYxML+LXObAWH+9wjYH53k3ApOznLI4pWUBbMWHqOMYqD/Q==",
	[proc]: "sha512-Cv4rjMjKrdv7GVTq4r/x5XMGcomwepZvsGelJQRb1Z746+FkmM3xCl/YhCx178krfteuuPOvcXoSK4mPkiuT0w==",
};
const original = "7c65da012661937c45e31a579bb18f1618d4ee630c30092ad0d146d4e826d91b";
const patched = "34007eed372c4ed6ba68e1d7280818c3dfd71e8eace6a678ecc7bcd5aa0cf845";
const patchDigest = "8c87c649daff0f767cb7df2b8577b1605a952d67143daf12f42030795ffe342e";

function sha256(bytes) {
	return createHash("sha256").update(bytes).digest("hex");
}

function check(condition, message) {
	if (!condition) throw new Error(`Chlorophytum hint compiler: ${message}`);
}

function readPinnedFile(file, digest) {
	const bytes = readFileSync(file);
	check(sha256(bytes) === digest, `unexpected bytes at ${file}`);
	return bytes;
}

function resolveExact(parent, id, expectedFile) {
	const expected = path.join(root, "node_modules", expectedFile);
	const actual = createRequire(parent).resolve(id);
	check(
		actual === expected && realpathSync(expected) === expected,
		`unexpected resolution of ${id}: ${actual}`,
	);
	return actual;
}

function verifyLock(lock) {
	for (const [name, integrity] of Object.entries(pinned)) {
		const pkg = lock.packages?.[`node_modules/${name}`];
		const unscoped = name.split("/")[1];
		const source = `https://registry.npmjs.org/${name}/-/${unscoped}-${version}.tgz`;
		check(
			pkg?.version === version && pkg.resolved === source && pkg.integrity === integrity,
			`unexpected lock entry for ${name}`,
		);
		const packageFile = resolveExact(
			path.join(root, "package.json"),
			`${name}/package.json`,
			`${name}/package.json`,
		);
		const installed = JSON.parse(readFileSync(packageFile));
		check(
			installed.name === name && installed.version === version,
			`unexpected installed package at ${packageFile}`,
		);
	}
}

function compilerPaths() {
	const entry = resolveExact(path.join(root, "package.json"), cli, `${cli}/lib/index.js`);
	const procEntry = resolveExact(entry, proc, `${proc}/lib/index.js`);
	const instruct = resolveExact(procEntry, "./instruct", `${proc}/lib/instruct/index.js`);
	const target = resolveExact(instruct, "./procs", `${proc}/lib/instruct/procs.js`);
	readPinnedFile(entry, "1dbc902ca23072e99c8c6e5d8c51a278cc77cd73ffc3f72f08ee94f858400ea3");
	readPinnedFile(procEntry, "1641577df7d7d69b78247de4363a555df3bff83a71da2d0d6d192621cdfcea4d");
	readPinnedFile(instruct, "a65ff4ceca1aebff0ee06ed3e15c68eccb898b1b204b325069c925c924a9fe32");
	return { entry, target };
}

function applyPatch(target, bytes, patch) {
	const needle = Buffer.from(patch.before);
	const index = bytes.indexOf(needle);
	check(
		index >= 0 && bytes.indexOf(needle, index + needle.length) < 0,
		"patch must match exactly one line",
	);
	const result = Buffer.concat([
		bytes.subarray(0, index),
		Buffer.from(patch.after),
		bytes.subarray(index + needle.length),
	]);
	check(sha256(result) === patched, "patch produced unexpected bytes");

	const temporary = `${target}.${process.pid}.tmp`;
	const fd = openSync(temporary, "wx", statSync(target).mode & 0o777);
	try {
		try {
			writeFileSync(fd, result);
		} finally {
			closeSync(fd);
		}
		// A concurrent identical installation is safe, but unknown bytes must never be overwritten.
		const current = sha256(readFileSync(target));
		check(
			current === original || current === patched,
			`compiler changed while patching ${target}`,
		);
		renameSync(temporary, target);
	} catch (error) {
		rmSync(temporary, { force: true });
		throw error;
	}
}

export function verifyHintCompiler(apply = false) {
	verifyLock(JSON.parse(readFileSync(path.join(root, "package-lock.json"))));
	const patch = JSON.parse(
		readPinnedFile(new URL("./chlorophytum-0.50.0.patch.json", import.meta.url), patchDigest),
	);
	const { entry, target } = compilerPaths();
	const bytes = readFileSync(target);
	const actual = sha256(bytes);
	if (apply && actual === original) applyPatch(target, bytes, patch);
	check(
		sha256(readFileSync(target)) === patched,
		`expected patched bytes at ${target} (run npm ci or npm install); found ${actual}`,
	);
	return { entry, target, version, original, patched, patch: patchDigest };
}

function main([action, ...args]) {
	if (action === "--apply" || action === "--check") {
		console.log(JSON.stringify(verifyHintCompiler(action === "--apply")));
		return;
	}
	check(action === "instruct", "expected --apply, --check or instruct");
	const compiler = verifyHintCompiler();
	check(
		!requireFromRoot.cache[compiler.target],
		`unexpected preloaded compiler at ${compiler.target}`,
	);
	process.argv = [process.execPath, compiler.entry, action, ...args];
	requireFromRoot(compiler.entry);
	check(requireFromRoot.cache[compiler.target]?.loaded, `CLI did not load ${compiler.target}`);
	readPinnedFile(compiler.target, patched);
	console.log(`[hint-compiler] loaded ${compiler.target} sha256=${patched}`);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
	try {
		main(process.argv.slice(2));
	} catch (error) {
		console.error(error.message);
		process.exitCode = 1;
	}
}
