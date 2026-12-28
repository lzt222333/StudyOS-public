"""Storage checks that require neither a database nor an HTTP server."""

import traceback
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from studyos.storage.attachment_storage import AttachmentStorage


class AttachmentPathPrivacyTest(unittest.TestCase):
    def test_tagged_write_and_cleanup_errors_hide_path(self):
        with TemporaryDirectory() as tmp:
            storage = AttachmentStorage(Path(tmp))
            key = storage.new_conversation_path("png", b"synthetic")
            target = storage.resolve(key)
            storage.write(key, b"synthetic")
            try:
                storage.write(key, b"replacement")
            except FileExistsError as error:
                self.assertIsNotNone(error.errno)
                self.assertNotIn(target.name, traceback.format_exc())
            else:
                self.fail("Exclusive creation must reject a collision")
            self.assertEqual(target.read_bytes(), b"synthetic")
            target.unlink()
            target.mkdir()
            try:
                storage.delete(key)
            except OSError:
                self.assertNotIn(target.name, traceback.format_exc())
            else:
                self.fail("A directory must not be deleted as a file")
            self.assertTrue(target.is_dir())
