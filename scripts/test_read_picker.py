from scripts.preview_smoke import picker_target


def test_file_before_preview():
    name = "Trial.png"
    item = {"text": "Trial", "content-desc": "", "enabled": "true"}
    preview = dict(item, text="", **{"content-desc": "Preview Trial.png"})
    assert picker_target([preview, item], name) is item
    assert picker_target([preview], name) is None
    assert picker_target([item, item.copy()], name) is None
