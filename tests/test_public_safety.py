# -*- coding: utf-8 -*-
"""Tracked files are fit to publish.

PNG files carry no metadata chunks, and no file holds a home directory path or a personal
address. Needs neither QGIS nor GDAL.
"""

import os
import re
import struct
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_METADATA_CHUNKS = (b"tEXt", b"iTXt", b"zTXt", b"eXIf")

# A home directory with a real account name; <name>, %USERNAME% and $USER do not match.
HOME_PATH = re.compile(rb"(?:[A-Za-z]:|/[a-z])?[\\/]+(?:Users|home)[\\/]+(?!Public\b|runner\b|qgis\b)\w+", re.I)
PERSONAL_EMAIL = re.compile(rb"[\w.+-]+@(?:gmail|yahoo|outlook|hotmail|icloud)\.[a-z.]+", re.I)


def tracked_files():
    """Paths of the tracked files.

    Where Git cannot list them (no Git in a CI container, a source archive), every file
    is checked instead, so the check is never skipped without a word.
    """
    command = ["git", "-c", "safe.directory=*", "-C", REPO, "ls-files", "-z"]
    try:
        listed = subprocess.run(command, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return all_files()
    return [name for name in listed.stdout.decode("utf-8").split("\0") if name]


def all_files():
    found = []
    for folder, subfolders, names in os.walk(REPO):
        subfolders[:] = [s for s in subfolders if s not in (".git", "__pycache__", "node_modules")]
        found += [os.path.relpath(os.path.join(folder, name), REPO) for name in names]
    return found


def read(name):
    with open(os.path.join(REPO, name), "rb") as handle:
        return handle.read()


def png_metadata_chunks(data):
    """The types of the metadata chunks of a PNG, each named once."""
    found = []
    position = len(PNG_SIGNATURE)
    while position + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[position : position + 8])
        if kind in PNG_METADATA_CHUNKS and kind.decode() not in found:
            found.append(kind.decode())
        position += length + 12  # length, type and CRC around the data
    return found


class TestPngMetadataCheck(unittest.TestCase):
    """The check itself finds what it is meant to find."""

    @staticmethod
    def _png(*kinds):
        return PNG_SIGNATURE + b"".join(struct.pack(">I4s", 0, kind) + b"\0\0\0\0" for kind in kinds)

    def test_each_metadata_chunk_is_found(self):
        for kind in PNG_METADATA_CHUNKS:
            with self.subTest(kind=kind):
                self.assertEqual(png_metadata_chunks(self._png(b"IHDR", kind, b"IEND")), [kind.decode()])

    def test_image_chunks_are_not_reported(self):
        self.assertEqual(png_metadata_chunks(self._png(b"IHDR", b"pHYs", b"IDAT", b"IEND")), [])


class TestPatterns(unittest.TestCase):
    """The samples are joined at run time, so that this file does not match itself."""

    def test_home_paths_of_an_account_are_found(self):
        for parts in (("C:\\", "Users\\", "someone\\data"), ("/c/", "Users/", "someone"), ("/", "home/", "someone/x")):
            with self.subTest(parts=parts):
                self.assertTrue(HOME_PATH.search("".join(parts).encode()))

    def test_placeholders_and_shared_accounts_are_not(self):
        for parts in (("C:\\", "Users\\", "<name>"), ("C:\\", "Users\\", "%USERNAME%"), ("C:\\", "Users\\", "Public")):
            with self.subTest(parts=parts):
                self.assertFalse(HOME_PATH.search("".join(parts).encode()))

    def test_personal_addresses_are_found_and_noreply_is_not(self):
        self.assertTrue(PERSONAL_EMAIL.search(("a.person@" + "gmail.com").encode()))
        self.assertFalse(PERSONAL_EMAIL.search(("1+name@users.noreply." + "github.com").encode()))


class TestTrackedFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = tracked_files()

    def test_png_files_carry_no_metadata(self):
        found = []
        for name in self.files:
            if name.lower().endswith(".png"):
                found += [f"{name}: {kind}" for kind in png_metadata_chunks(read(name))]
        self.assertEqual(found, [], "remove these metadata chunks from the files")

    def test_no_home_directory_path_or_personal_address(self):
        found = []
        for name in self.files:
            data = read(name)
            for pattern in (HOME_PATH, PERSONAL_EMAIL):
                if pattern.search(data):
                    found.append(name)
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
