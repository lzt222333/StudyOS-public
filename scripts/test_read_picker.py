from scripts.preview_smoke import picker_target


def test_file_before_preview():
    name = "Trial.png"
    item = {"text": "Trial", "content-desc": "", "enabled": "true"}
    preview = dict(item, text="", **{"content-desc": "Preview Trial.png"})
    assert picker_target([preview, item], name) is item
    assert picker_target([preview], name) is None
    assert picker_target([item, item.copy()], name) is None


def test_visible_document_only():
    from scripts.preview_smoke import clipped
    area = (8, 112, 632, 1320)
    assert clipped({"bounds": "[24,1340][610,1440]"}, area) is None
    assert clipped({"bounds": "[-210,500][-10,620]"}, area) is None
    assert clipped({"bounds": "[0,1250][640,1500]"}, area)["bounds"] == "[8,1250][632,1320]"
