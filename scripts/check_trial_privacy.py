"""Check the public trial overlay locally and its merged debug manifest after assembly."""
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

APP = Path(__file__).resolve().parents[1] / "android/app"
TRIAL = APP / "src/publicTrial"
MAIN = APP / "src/main"
ID = "com.studyos.android.minimal.publictrial"
A = "{http://schemas.android.com/apk/res/android}"
DOMAINS = set("root file database sharedpref external device_root device_file device_database device_sharedpref".split())


def exclusions(section):
    assert len(section) == len(DOMAINS)
    assert {node.get("domain") for node in section} == DOMAINS
    for node in section:
        assert node.tag == "exclude" and node.get("path") == "."


def policy(app):
    assert app.get(A + "allowBackup") == "false"
    assert app.get(A + "fullBackupContent") == "@xml/trial_backup"
    assert app.get(A + "dataExtractionRules") == "@xml/trial_extraction"
    assert A + "backupAgent" not in app.attrib


def provider(app, package):
    providers = app.findall(f"provider[@{A}name='androidx.core.content.FileProvider']")
    assert len(providers) == 1
    p = providers[0]
    assert p.get(A + "authorities") == package + ".files"
    assert p.get(A + "exported") == "false" and p.get(A + "grantUriPermissions") == "true"
    metadata = p.find(f"meta-data[@{A}name='android.support.FILE_PROVIDER_PATHS']")
    assert metadata.get(A + "resource") == "@xml/file_paths"


def check(merged):
    policy(ET.parse(TRIAL / "AndroidManifest.xml").find("application"))
    provider(ET.parse(MAIN / "AndroidManifest.xml").find("application"), "${applicationId}")
    paths = ET.parse(MAIN / "res/xml/file_paths.xml").getroot()
    assert len(paths) == 2 and {(p.tag, p.get("path")) for p in paths} == {
        ("cache-path", "camera/"), ("files-path", "minimal/")}
    xml = TRIAL / "res/xml"
    legacy = ET.parse(xml / "trial_backup.xml").getroot()
    assert legacy.tag == "full-backup-content"
    exclusions(legacy)
    modern = ET.parse(xml / "trial_extraction.xml").getroot()
    assert modern.tag == "data-extraction-rules"
    assert [n.tag for n in modern] == ["cloud-backup", "device-transfer"]
    for section in modern:
        exclusions(section)
    print("PASS trial exclusions and FileProvider roots")
    if merged:
        files = list((APP / "build/intermediates").glob("merged_manifest*/debug/**/AndroidManifest.xml"))
        assert files, "Missing merged debug manifest"
        for path in files:
            root = ET.parse(path).getroot()
            assert root.get("package") == ID
            app = root.find("application")
            policy(app)
            provider(app, ID)
        print("PASS merged trial manifest and FileProvider authority")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    check("--merged" in sys.argv)
