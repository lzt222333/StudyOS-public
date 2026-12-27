"""Sign two builds with one disposable key. Keep the second default signature as control."""
import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path


def prepare(gradle, dest):
    assert __debug__ and os.getenv("GITHUB_ACTIONS") == "true"
    with tempfile.TemporaryDirectory(dir=dest) as folder:
        key = Path(folder) / "fixture.p12"
        password = secrets.token_hex(24)
        subprocess.run(["keytool", "-genkeypair", "-storetype", "PKCS12", "-keystore", key,
                        "-storepass:env", "FIXTURE_PASS", "-alias", "trial", "-keyalg", "RSA",
                        "-keysize", "2048", "-validity", "2", "-dname", "CN=Synthetic Trial"],
                       env=dict(os.environ, FIXTURE_PASS=password), capture_output=True, check=True)
        fingerprints = []
        for code in (3, 4):
            subprocess.run([gradle, "--no-daemon", "-PstudyosPublicTrial=true",
                            f"-PtrialVersionCode={code}", ":app:assembleDebug"], check=True)
            result = subprocess.run(["bash", "../scripts/sign_local_trial.sh", key, str(code),
                                     dest / f"trial-{code}.apk"], input=password + "\n",
                                    text=True, capture_output=True, check=True)
            match = re.findall(r"certificate SHA-256 digest: ([a-fA-F0-9]{64})", result.stdout)
            assert len(match) == 1
            fingerprints.append(match[0])
        assert fingerprints[0] == fingerprints[1]
        print("PASS matching temporary trial certificate SHA256", fingerprints[0])


if __name__ == "__main__":
    import sys
    prepare(sys.argv[1], Path(os.environ["RUNNER_TEMP"]))
