"""The whole suite in parts side by side, each a process of its own, six at a time.

    artifacts\\tools\\python313\\python.exe -X utf8 tools\\run_tests.py [part of a name ...]

The long modules go by test class, a few to a part. Prints what failed and the
number of tests; the exit code is 1 when something failed.
"""

import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LONG = {"test_pipeline", "test_plugin", "test_viewers"}
PART = 14


def parts():
	"""(file, its test classes, none for all of them), ``PART`` tests or so in each."""
	for path in sorted((REPO / "tests").glob("test_*.py")):
		if path.stem not in LONG:
			yield path.name, ()
			continue
		names, count = [], 0
		text = path.read_text(encoding="utf-8")
		for name, body in re.findall(r"^class (\w+)\(.*?\):\n(.*?)(?=^class |\Z)", text, re.S | re.M):
			tests = body.count("\tdef test_")
			if not tests:
				continue
			names.append(name)
			count += tests
			if count >= PART:
				yield path.name, tuple(names)
				names, count = [], 0
		if names:
			yield path.name, tuple(names)


def run(part):
	file, names = part
	command = [
		sys.executable,
		"-X",
		"utf8",
		"-m",
		"unittest",
		"discover",
		"-s",
		"tests",
		"-t",
		".",
		"-p",
		file,
	]
	for name in names:
		command += ["-k", f"*.{name}.*"]
	result = subprocess.run(
		command, cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace"
	)
	found = re.search(r"^Ran (\d+) tests? in", result.stderr, re.M)
	return part, int(found[1]) if found else 0, result.returncode, result.stderr


def main():
	words = sys.argv[1:]
	wanted = [part for part in parts() if not words or any(word in f"{part}" for word in words)]
	started = time.monotonic()
	total = failed = 0
	with ThreadPoolExecutor(6) as pool:
		for (file, names), count, code, output in pool.map(run, wanted):
			total += count
			if code or not count:
				failed += 1
				print(f"== {file} {' '.join(names)}\n{output[-3000:]}")
	print(f"{total} tests in {len(wanted)} parts, {failed} parts failed, {time.monotonic() - started:.0f} s")
	return 1 if failed else 0


if __name__ == "__main__":
	sys.exit(main())
