"""Synthetic API 36 geometry tests. Run as python -m scripts.check_followup."""
from unittest import TestCase, main
from unittest.mock import patch
from scripts.read_smoke import send_followup, ui


class Followup(TestCase):
    def exercise(self, initial, expected_swipes, allowed=True):
        field = {"class": "android.widget.EditText", "text": ui.NEXT, "content-desc": "",
                 "bounds": "[72,1050][568,1146]", "enabled": "true", "focused": "true"}
        viewport = dict(field, **{"class": "android.widget.ScrollView", "text": "",
                                  "bounds": "[0,199][640,1288]"})
        button = dict(field, **{"class": "android.widget.TextView", "text": "↑",
                                "bounds": "[497,1146][568,1245]", "content-desc": "发送问题"})
        frames = iter([[field, viewport] + ([] if initial is None else [dict(button, **initial)]),
                       [field, viewport, button]])
        with patch.object(ui, "wait_for", lambda _, inspect: inspect(next(frames))), \
                patch.object(ui, "shell") as swipe, patch.object(ui, "tap") as tap:
            if allowed:
                send_followup()
                tap.assert_called_once_with(button)
            else:
                with self.assertRaises(AssertionError):
                    send_followup()
                tap.assert_not_called()
            self.assertEqual(swipe.call_count, expected_swipes)

    def test_visible(self):
        self.exercise({}, 0)

    def test_missing(self):
        self.exercise(None, 1)

    def test_clipped(self):
        self.exercise({"bounds": "[497,1280][568,1288]"}, 1)

    def test_disabled(self):
        self.exercise({"enabled": "false"}, 0, False)


if __name__ == "__main__":
    main()
