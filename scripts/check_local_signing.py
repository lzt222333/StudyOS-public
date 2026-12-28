"""Exercise the signing CLI on manifest-only fixtures and disposable local keys."""
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from sign_local_trial import ROOT, TRIAL, tools


def check():
    aapt, signer = tools()
    platform = Path(os.environ["ANDROID_HOME"]).resolve() / "platforms/android-36/android.jar"
    with tempfile.TemporaryDirectory(prefix="StudyOS 试用 ") as directory:
        base = Path(directory)
        key = base / "试用 key.p12"
        secret = secrets.token_hex(24).encode()
        def invoke(args, data=b"", env=None):
            result = subprocess.run(args, cwd=base, capture_output=True, input=data,
                                    timeout=100, env=env)
            assert secret not in result.stdout + result.stderr
            return result

        result = invoke(["keytool", "-genkeypair", "-alias", "trial", "-keyalg", "RSA",
                         "-keysize", "2048", "-storetype", "PKCS12", "-keystore", "trial.p12",
                         "-validity", "1", "-dname", "CN=Disposable"], (secret + b"\n") * 3)
        assert result.returncode == 0
        cert = invoke(["keytool", "-exportcert", "-alias", "trial", "-keystore", "trial.p12"],
                      secret + b"\n")
        assert cert.returncode == 0 and cert.stdout
        expected = hashlib.sha256(cert.stdout).hexdigest()
        (base / "trial.p12").rename(key)
        for code in ("3", "4"):
            manifest = f"""<manifest xmlns:android="http://schemas.android.com/apk/res/android"
                package="{TRIAL}" android:versionCode="{code}">
                <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="36"/>
                <application android:debuggable="true" android:hasCode="false"/>
                </manifest>"""
            (base / "AndroidManifest.xml").write_text(manifest, encoding="utf-8")
            result = invoke([aapt, "package", "-M", "AndroidManifest.xml", "-I", platform,
                             "-F", "fixture.apk"])
            assert result.returncode == 0, "fixture packaging"
            apk = base / f"输入 {code}.apk"
            (base / "fixture.apk").rename(apk)
            original = apk.read_bytes()
            out = base / f"输出 {code}.apk"

            def attempt(error=None, source=apk, store=key, version=code, target=out,
                        pin=expected, pwd=secret, env=None):
                result = invoke([sys.executable, ROOT / "scripts/sign_local_trial.py",
                                 source, store, version, target, pin], pwd + b"\n", env)
                if error:
                    assert result.returncode != 0 and error.encode() in result.stderr, error
                else:
                    assert result.returncode == 0 and expected.encode() in result.stdout, "sign CLI"
                assert apk.read_bytes() == original

            if code == "3":
                attempt("Build-Tools", env=dict(os.environ, ANDROID_HOME=str(base)))
                attempt("Missing input", source=base / "missing.apk")
                attempt("outside the repository", store=ROOT / "README.md")
                attempt("Wrong trial", version="4")
                attempt("new external", target=apk)
                attempt("Signing failed", pwd=secrets.token_hex(24).encode())
                attempt("Certificate mismatch", pin="0" * 64)
                assert not out.exists()
                print("PASS missing SDK/input, repository key, version, input collision, password and pin")
            attempt()
            signed = out.read_bytes()
            attempt("new external")
            assert out.read_bytes() == signed
            # Avoid passing a Unicode filename through the Windows Java launcher.
            copy = base / "verify.apk"
            copy.write_bytes(out.read_bytes())
            assert copy.read_bytes() == signed, "output copy changed"
            report = invoke([*signer, "verify", "--print-certs", copy.name])
            assert report.returncode == 0, "published APK verification failed"
            assert expected.encode() in report.stdout, "published certificate mismatch"
            print("PASS Unicode paths, no overwrite and same verified certificate for version", code)
    assert not base.exists()
    print("PASS disposable directory removed")


if __name__ == "__main__":
    check()
