"""Optional local trial signing from PowerShell. No Gradle or signing defaults changed."""
import argparse
import getpass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import warnings

ROOT = Path(__file__).resolve().parents[1]
TRIAL = "com.studyos.android.minimal.publictrial"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def tools():
    sdk = os.environ.get("ANDROID_HOME")
    require(sdk, "Set ANDROID_HOME.")
    folder = Path(sdk).resolve() / "build-tools" / "36.0.0"
    aapt = folder / ("aapt.exe" if os.name == "nt" else "aapt")
    jar = folder / "lib" / "apksigner.jar"
    require(aapt.is_file() and jar.is_file(), "Install Android Build-Tools 36.0.0.")
    java = shutil.which("java")
    require(java, "Put JDK 17 or newer on PATH.")
    return aapt, [java, "-jar", str(jar)]


def run(args, cwd, error, data=b""):
    result = subprocess.run(args, cwd=cwd, input=data, capture_output=True, timeout=90)
    require(result.returncode == 0, error)
    return result.stdout.decode("utf-8", errors="replace")


def java_path(path):
    # Some Windows JDK launchers convert arguments through the legacy code page.
    if os.name == "nt" and not str(path).isascii():
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
        if 0 < n < len(buf) and os.path.samefile(buf.value, path):
            return buf.value
    return path


def password():
    if not sys.stdin.isatty():
        return sys.stdin.buffer.readline().rstrip(b"\r\n")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass("Trial PKCS12 password: ").encode("utf-8")


def sign(apk, key, version, output, expected):
    require(key.is_file() and not key.resolve().is_relative_to(ROOT), "Use a key outside the repository.")
    require(apk.is_file(), "Missing input APK.")
    require(output.suffix.lower() == ".apk" and output.parent.is_dir()
            and not output.parent.resolve().is_relative_to(ROOT)
            and not os.path.lexists(output), "Use a new external APK path.")
    require(re.fullmatch("[1-9][0-9]*", version), "Invalid version code.")
    expected = expected.replace(":", "").lower()
    require(re.fullmatch("[a-f0-9]{64}", expected), "Expected certificate SHA-256 required.")
    aapt, signer = tools()
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        # Keep native tool arguments ASCII even with Unicode parent directories.
        shutil.copyfile(apk, Path(tmp) / "input.apk")
        info = run([aapt, "dump", "badging", "input.apk"], tmp, "Cannot read input APK.")
        require(f"package: name='{TRIAL}' versionCode='{version}'" in info
                and "application-debuggable" in info, "Wrong trial ID, version or debug flag.")
        secret = password()
        require(secret, "Password required.")
        run([*signer, "sign", "--ks", java_path(key.resolve()), "--ks-key-alias", "trial",
             "--ks-pass", "stdin", "--v4-signing-enabled", "false",
             "--out", "signed.apk", "input.apk"], tmp, "Signing failed.", secret + b"\n")
        report = run([*signer, "verify", "--print-certs", "signed.apk"], tmp, "Verification failed.")
        fingerprints = re.findall(r"Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})", report)
        require([s.lower() for s in fingerprints] == [expected], "Certificate mismatch.")
        os.link(Path(tmp) / "signed.apk", output)
        print("Verified trial version", version, "certificate SHA-256", expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("apk", "key", "version", "output", "expected"):
        parser.add_argument(name, type=Path if name in ("apk", "key", "output") else str)
    try:
        sign(**vars(parser.parse_args()))
    except ValueError as error:
        sys.exit(str(error))
    except (OSError, EOFError, getpass.GetPassWarning, subprocess.TimeoutExpired):
        sys.exit("Signing stopped. Check paths, console and hard-link support.")
