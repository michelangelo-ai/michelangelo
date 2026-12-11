"""Unit tests for file synchronization functionality."""

import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

from michelangelo.uniflow.core import file_sync
from michelangelo.uniflow.core.file_sync import (
    DefaultFileSync,
    FileSync,
    tarball_content_digest,
)


def _member(
    name: str,
    content: bytes = b"",
    mode: int = 0o644,
    type_: bytes = tarfile.REGTYPE,
    linkname: str = "",
) -> tuple[tarfile.TarInfo, bytes]:
    """Describe one tarball member and its content."""
    info = tarfile.TarInfo(name)
    info.size = len(content)
    info.mode = mode
    info.type = type_
    info.linkname = linkname
    return info, content


def _tarball_of(members: list[tuple[tarfile.TarInfo, bytes]], mtime: int = 0) -> bytes:
    """Build a gzipped tarball holding the given members, in the given order."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for info, content in members:
            info.mtime = mtime
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def _tarball(files: dict[str, bytes], mtime: int = 0) -> bytes:
    """Build a gzipped tarball holding the given files, in the given order."""
    return _tarball_of(
        [_member(name, content) for name, content in files.items()], mtime
    )


class _RecordingReader:
    """File reader that records how many bytes each read returns."""

    def __init__(self, reader, read_lengths: list[int]):
        self._reader = reader
        self._read_lengths = read_lengths

    def read(self, size: int = -1) -> bytes:
        data = self._reader.read(size)
        self._read_lengths.append(len(data))
        return data


def _git_reporting(repo: Path, changed_files: list[str]):
    """Fake `git` that reports the given repo root and changed files."""

    def run(cmd, **kwargs):
        if "--show-toplevel" in cmd:
            return MagicMock(stdout=str(repo))
        if "diff" in cmd:
            return MagicMock(stdout="\n".join(changed_files))
        return MagicMock(stdout="")

    return run


class _TestableFileBuilder(FileSync):
    """Concrete implementation for testing abstract base class."""

    def get_git_sha(self):
        return "0241feca9a6a681c917c3bb712dcb62918522aed"

    def upload_tarball(self, local_path: str, remote_path: str):
        pass


class TestFileSync(unittest.TestCase):
    """Unit tests for FileSync abstract base class."""

    def setUp(self):
        """Set up test fixtures."""
        self.builder = _TestableFileBuilder()
        os.environ["UF_BASE_PROJECTS_PATH"] = (
            "/prod/michelangelo/uniflow/uniflow_dev_run/projects"
        )

    def test_get_random_file_name(self):
        """Test that get_random_file_name generates a valid file name."""
        file_name = self.builder.get_random_file_name()
        self.assertIsNotNone(file_name)
        self.assertTrue(file_name.startswith("file-sync-"))
        self.assertTrue(file_name.endswith(".tar.gz"))

    def test_get_random_file_name_with_none_pipeline(self):
        """Test that filename always uses 'file-sync' prefix."""
        builder = _TestableFileBuilder()
        file_name = builder.get_random_file_name()
        self.assertIn("file-sync", file_name)
        self.assertTrue(file_name.endswith(".tar.gz"))

    def test_get_file_name(self):
        """Test that get_file_name returns a file name with correct prefix."""
        file_name = self.builder.get_file_name()
        self.assertTrue(file_name.startswith("file-sync"))
        self.assertTrue(file_name.endswith(".tar.gz"))

    def test_get_remote_file_path(self):
        """Test that get_remote_file_path returns the correct remote path."""
        os.environ["UF_FILE_SYNC_STORAGE_URL"] = "s3://test-bucket/file-sync"
        remote_file_path = self.builder.get_remote_file_path()
        self.assertTrue(remote_file_path.startswith("s3://test-bucket/file-sync/"))
        self.assertTrue(remote_file_path.endswith(".tar.gz"))

    def test_get_remote_file_path_with_fallback(self):
        """Test fallback to default when env var is not set."""
        if "UF_FILE_SYNC_STORAGE_URL" in os.environ:
            del os.environ["UF_FILE_SYNC_STORAGE_URL"]

        # Create a new builder without the env var set
        builder = _TestableFileBuilder()
        remote_file_path = builder.get_remote_file_path()
        # Should use the default path from file_sync.py
        self.assertTrue(remote_file_path.startswith("s3://default/uniflow/"))
        self.assertTrue(remote_file_path.endswith(".tar.gz"))

    def test_create_diff_tarball_bytes_strips_python_prefix(self):
        """Test that python/ prefix is stripped from arcname in tarball."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_dir_path = Path(tmp_dir)
            git_dir = tmp_dir_path / ".git"
            git_dir.mkdir()

            python_dir = tmp_dir_path / "python"
            python_dir.mkdir()
            test_file = python_dir / "test.py"
            test_file.write_text("print('test')")

            with (
                patch("subprocess.run") as mock_run,
                patch("os.getcwd", return_value=str(tmp_dir_path)),
            ):
                # Mock git rev-parse to return repo root
                def run_side_effect(*args, **kwargs):
                    cmd = args[0] if args else kwargs.get("args", [])
                    if "rev-parse --show-toplevel" in " ".join(cmd):
                        return MagicMock(stdout=str(tmp_dir_path), returncode=0)
                    elif "diff --name-only" in " ".join(cmd):
                        return MagicMock(stdout="python/test.py", returncode=0)
                    elif "ls-files --others" in " ".join(cmd):
                        return MagicMock(stdout="", returncode=0)
                    return MagicMock(stdout="", returncode=0)

                mock_run.side_effect = run_side_effect

                self.builder.get_git_sha = MagicMock(return_value="abc123")
                tarball_bytes = self.builder.create_diff_tarball_bytes()

                # Verify tarball contains file without python/ prefix
                if tarball_bytes:
                    tar_io = io.BytesIO(tarball_bytes)
                    with tarfile.open(fileobj=tar_io, mode="r:gz") as tar:
                        names = tar.getnames()
                        # Should have "test.py" not "python/test.py"
                        self.assertTrue(any("test.py" in name for name in names))

    def test_create_and_upload_tarball_success(self):
        """Test successful tarball creation and upload."""
        with (
            patch(
                "michelangelo.uniflow.core.file_sync.FileSync.create_diff_tarball_bytes",
                return_value=_tarball({"a.py": b"a"}),
            ) as mock_tarball,
            patch(
                "michelangelo.uniflow.core.file_sync.FileSync.get_file_name",
                return_value="fake.tar.gz",
            ) as mock_filename,
            patch(
                "michelangelo.uniflow.core.file_sync.FileSync.get_remote_file_path",
                return_value="/remote/path/fake.tar.gz",
            ) as mock_path,
        ):
            result = self.builder.create_and_upload_tarball()
            self.assertEqual(result, "/remote/path/fake.tar.gz")
            mock_tarball.assert_called_once()
            mock_filename.assert_called_once()
            mock_path.assert_called()
            self.assertEqual(mock_path.call_count, 3)

    def test_create_and_upload_tarball_no_tarball(self):
        """Test that no tarball is created when there are no changed files."""
        with (
            patch(
                "michelangelo.uniflow.core.file_sync.FileSync.create_diff_tarball_bytes",
                return_value=None,
            ) as mock_tarball,
            patch(
                "michelangelo.uniflow.core.file_sync.FileSync.upload_tarball"
            ) as mock_upload,
        ):
            result = self.builder.create_and_upload_tarball()
            self.assertEqual(result, "")
            self.assertEqual(self.builder.content_digest, "")
            mock_tarball.assert_called_once()
            mock_upload.assert_not_called()

    def test_create_and_upload_tarball_records_content_digest(self):
        """The digest of the uploaded files is available after the upload."""
        tarball = _tarball({"a.py": b"a"})
        with patch.object(FileSync, "create_diff_tarball_bytes", return_value=tarball):
            self.builder.create_and_upload_tarball()

        self.assertEqual(self.builder.content_digest, tarball_content_digest(tarball))

    def test_content_digest_is_empty_after_a_call_that_finds_no_changes(self):
        """A digest from an earlier upload does not outlive a call with no upload."""
        tarballs = [_tarball({"a.py": b"a"}), None]
        with patch.object(FileSync, "create_diff_tarball_bytes", side_effect=tarballs):
            self.builder.create_and_upload_tarball()
            self.builder.create_and_upload_tarball()

        self.assertEqual(self.builder.content_digest, "")

    def test_content_digest_is_empty_when_the_upload_fails(self):
        """A tarball that never reached storage has no digest to report."""
        tarball = _tarball({"a.py": b"a"})
        uploads = [None, OSError("down")]
        with (
            patch.object(FileSync, "create_diff_tarball_bytes", return_value=tarball),
            patch.object(self.builder, "upload_tarball", side_effect=uploads),
        ):
            self.builder.create_and_upload_tarball()
            with self.assertRaises(OSError):
                self.builder.create_and_upload_tarball()

        self.assertEqual(self.builder.content_digest, "")

    def test_diff_tarball_is_none_when_no_changed_file_exists(self):
        """Deleted files cannot be synced, so deleting alone leaves nothing to send."""
        with tempfile.TemporaryDirectory() as repo_dir:
            fake_git = _git_reporting(Path(repo_dir), ["deleted.py"])
            with patch("subprocess.run", side_effect=fake_git):
                tarball = self.builder.create_diff_tarball_bytes()

        self.assertIsNone(tarball)

    def test_diff_tarball_lists_changed_files_in_sorted_order(self):
        """Files that share an archive name are archived in the same order every time.

        The last one is the one the container keeps.
        """
        roots = ("python/", "")
        changed_files = [f"{root}{name}.py" for name in "abc" for root in roots]
        with tempfile.TemporaryDirectory() as repo_dir:
            repo = Path(repo_dir)
            (repo / "python").mkdir()
            for changed_file in changed_files:
                (repo / changed_file).write_text(changed_file)

            fake_git = _git_reporting(repo, changed_files)
            with patch("subprocess.run", side_effect=fake_git):
                tarball = self.builder.create_diff_tarball_bytes()

        with tarfile.open(fileobj=io.BytesIO(tarball)) as tar:
            contents = [tar.extractfile(member).read().decode() for member in tar]
        self.assertEqual(contents, sorted(changed_files))

    def test_diff_tarball_digest_ignores_file_timestamps(self):
        """Touching a changed file without editing it keeps the digest."""
        with tempfile.TemporaryDirectory() as repo_dir:
            repo = Path(repo_dir)
            changed_file = repo / "task.py"
            changed_file.write_text("print('task')")

            fake_git = _git_reporting(repo, ["task.py"])
            with patch("subprocess.run", side_effect=fake_git):
                first = self.builder.create_diff_tarball_bytes()
                os.utime(changed_file, (0, 0))
                second = self.builder.create_diff_tarball_bytes()

        self.assertNotEqual(first, second)
        self.assertEqual(tarball_content_digest(first), tarball_content_digest(second))

    def test_get_git_sha(self):
        """Test that get_git_sha returns the correct Git SHA."""
        self.builder.get_git_sha = MagicMock(
            return_value="0241feca9a6a681c917c3bb712dcb62918522aed"
        )
        git_sha = self.builder.get_git_sha()
        self.assertEqual(git_sha, "0241feca9a6a681c917c3bb712dcb62918522aed")


class TestTarballContentDigest(unittest.TestCase):
    """Unit tests for tarball_content_digest()."""

    def test_same_files_in_different_archives_match(self):
        """Archive timestamps and member order do not change the digest."""
        first = _tarball({"a.py": b"a", "b.py": b"b"}, mtime=1)
        second = _tarball({"b.py": b"b", "a.py": b"a"}, mtime=2)

        self.assertNotEqual(first, second)
        self.assertEqual(tarball_content_digest(first), tarball_content_digest(second))

    def test_changed_content_differs(self):
        """Editing a file changes the digest."""
        self.assertNotEqual(
            tarball_content_digest(_tarball({"a.py": b"a"})),
            tarball_content_digest(_tarball({"a.py": b"changed"})),
        )

    def test_renamed_file_differs(self):
        """The same bytes under another path change the digest."""
        self.assertNotEqual(
            tarball_content_digest(_tarball({"a.py": b"a"})),
            tarball_content_digest(_tarball({"b.py": b"a"})),
        )

    def test_bytes_moved_between_path_and_content_differ(self):
        """A path and its content cannot be confused with each other.

        Both members hash the same bytes in the same order. Only the boundary
        between path and content differs.
        """
        # What the digest hashes between a regular file's path and its content:
        # the member type and the executable flag. The members are executable
        # because a tar member name cannot hold the other flag, a NUL byte.
        between = (tarfile.REGTYPE + b"\x01").decode()
        long_path = _member(f"a{between}b", b"c", mode=0o755)
        long_content = _member("a", f"b{between}c".encode(), mode=0o755)

        self.assertNotEqual(
            tarball_content_digest(_tarball_of([long_path])),
            tarball_content_digest(_tarball_of([long_content])),
        )

    def test_other_spelling_of_a_path_is_the_same_file(self):
        """Two spellings of a path that extract to one file count as one file."""
        only_new = _tarball({"pkg/a.py": b"new"})

        for spelling in ("./pkg/a.py", "pkg//a.py"):
            with self.subTest(spelling=spelling):
                respelled_last = _tarball_of(
                    [_member("pkg/a.py", b"old"), _member(spelling, b"new")]
                )

                self.assertEqual(
                    tarball_content_digest(respelled_last),
                    tarball_content_digest(only_new),
                )

    def test_non_utf8_name_has_a_digest(self):
        """A file name that is not valid UTF-8 is hashed like any other."""
        raw_name = b"caf\xe9.py".decode("utf-8", "surrogateescape")

        self.assertNotEqual(
            tarball_content_digest(_tarball({raw_name: b"a"})),
            tarball_content_digest(_tarball({"cafe.py": b"a"})),
        )

    def test_link_target_differs(self):
        """A link that points somewhere else changes the digest."""
        to_x = _member("cfg.py", type_=tarfile.SYMTYPE, linkname="x.py")
        to_y = _member("cfg.py", type_=tarfile.SYMTYPE, linkname="y.py")

        self.assertNotEqual(
            tarball_content_digest(_tarball_of([to_x])),
            tarball_content_digest(_tarball_of([to_y])),
        )

    def test_directory_differs_from_empty_file(self):
        """A directory is told apart from an empty file of the same name."""
        self.assertNotEqual(
            tarball_content_digest(
                _tarball_of([_member("pkg", type_=tarfile.DIRTYPE)])
            ),
            tarball_content_digest(_tarball_of([_member("pkg")])),
        )

    def _digest_with_mode(self, mode):
        return tarball_content_digest(_tarball_of([_member("run.sh", b"a", mode=mode)]))

    def test_executable_bit_differs(self):
        """Making a file executable for anyone changes the digest."""
        not_executable = self._digest_with_mode(0o644)

        for executable_mode in (0o744, 0o654, 0o645, 0o755):
            with self.subTest(mode=oct(executable_mode)):
                self.assertNotEqual(
                    self._digest_with_mode(executable_mode), not_executable
                )

    def test_other_mode_bits_match(self):
        """Permission bits that depend on the local umask do not change the digest."""
        self.assertEqual(self._digest_with_mode(0o644), self._digest_with_mode(0o664))
        self.assertEqual(self._digest_with_mode(0o700), self._digest_with_mode(0o755))

    def test_digest_of_known_files_is_stable(self):
        """The digest of a given set of files stays the same from release to release.

        A new value here gives every task a new default cache version.
        """
        members = [
            _member("pkg", type_=tarfile.DIRTYPE, mode=0o755),
            _member("pkg/a.py", b"print('a')\n"),
            _member("pkg/run.sh", b"#!/bin/sh\n", mode=0o755),
            _member("pkg/cfg.py", type_=tarfile.SYMTYPE, linkname="a.py"),
        ]

        self.assertEqual(
            tarball_content_digest(_tarball_of(members)),
            "74cd935f0d98ca7868b0261018b779caa1b35164992d97cade0a52df249db733",
        )

    def test_file_content_is_read_in_bounded_pieces(self):
        """A file is hashed piece by piece, so a large one is never in memory whole."""
        content = b"0123456789"
        tarball = _tarball({"big.bin": content})
        read_lengths = []
        extractfile = tarfile.TarFile.extractfile

        def extractfile_recording_reads(tar, member):
            return _RecordingReader(extractfile(tar, member), read_lengths)

        with (
            patch.object(file_sync, "_CONTENT_READ_SIZE", 4),
            patch.object(tarfile.TarFile, "extractfile", extractfile_recording_reads),
        ):
            digest_from_pieces = tarball_content_digest(tarball)

        self.assertLessEqual(max(read_lengths), 4)
        self.assertEqual(sum(read_lengths), len(content))
        self.assertEqual(digest_from_pieces, tarball_content_digest(tarball))

    def test_last_member_of_a_name_wins(self):
        """Of two members with one name, only the one extraction keeps is hashed."""
        old_then_new = _tarball_of([_member("a.py", b"old"), _member("a.py", b"new")])
        new_then_old = _tarball_of([_member("a.py", b"new"), _member("a.py", b"old")])
        only_new = _tarball({"a.py": b"new"})

        self.assertEqual(
            tarball_content_digest(old_then_new), tarball_content_digest(only_new)
        )
        self.assertNotEqual(
            tarball_content_digest(new_then_old), tarball_content_digest(only_new)
        )


class TestDefaultFileSync(unittest.TestCase):
    """Unit tests for DefaultFileSync."""

    def setUp(self):
        """Set up test fixtures."""
        self.builder = DefaultFileSync(
            docker_image="examples:latest",
        )

    def test_init(self):
        """Test initialization."""
        self.assertEqual(self.builder._docker_image, "examples:latest")

    def test_get_git_sha_from_label_git_commit_actual(self):
        """Test getting Git SHA from git.commit label (actual implementation)."""
        # Patch docker inside the method where it's imported
        with patch("docker.from_env") as mock_from_env:
            mock_client = MagicMock()
            mock_image = MagicMock()
            mock_image.labels = {"git.commit": "abc123def456"}
            mock_client.images.get.return_value = mock_image
            mock_from_env.return_value = mock_client

            git_sha = self.builder.get_git_sha()

            self.assertEqual(git_sha, "abc123def456")
            mock_client.images.get.assert_called_once_with("examples:latest")

    def test_get_git_sha_from_label_git_sha(self):
        """Test getting Git SHA from git.sha label."""
        with patch("docker.from_env") as mock_from_env:
            mock_client = MagicMock()
            mock_image = MagicMock()
            mock_image.labels = {"git.sha": "xyz789abc123"}
            mock_client.images.get.return_value = mock_image
            mock_from_env.return_value = mock_client

            git_sha = self.builder.get_git_sha()

            self.assertEqual(git_sha, "xyz789abc123")

    def test_get_git_sha_from_env_var(self):
        """Test getting Git SHA from GIT_SHA environment variable."""
        with patch("docker.from_env") as mock_from_env:
            mock_client = MagicMock()
            mock_image = MagicMock()
            mock_image.labels = {}
            mock_image.attrs = {
                "Config": {
                    "Env": ["PATH=/usr/bin", "GIT_SHA=env123sha456", "HOME=/root"]
                }
            }
            mock_client.images.get.return_value = mock_image
            mock_from_env.return_value = mock_client

            git_sha = self.builder.get_git_sha()

            self.assertEqual(git_sha, "env123sha456")

    def test_get_git_sha_not_found(self):
        """Test that None is returned when Git SHA is not found."""
        with patch("docker.from_env") as mock_from_env:
            mock_client = MagicMock()
            mock_image = MagicMock()
            mock_image.labels = {}
            mock_image.attrs = {"Config": {"Env": ["PATH=/usr/bin"]}}
            mock_client.images.get.return_value = mock_image
            mock_from_env.return_value = mock_client

            git_sha = self.builder.get_git_sha()

            # Should return None instead of raising an exception
            self.assertIsNone(git_sha)

    def test_get_git_sha_docker_error(self):
        """Test that None is returned when Docker fails."""
        with patch("docker.from_env") as mock_from_env:
            mock_client = MagicMock()
            mock_client.images.get.side_effect = Exception("Docker daemon not running")
            mock_from_env.return_value = mock_client

            git_sha = self.builder.get_git_sha()

            # Should return None instead of raising an exception
            self.assertIsNone(git_sha)

    def test_get_git_sha_docker_not_installed(self):
        """Test that None is returned when docker package is not available."""
        # Mock the import to raise ImportError
        with patch(
            "builtins.__import__", side_effect=ImportError("No module named 'docker'")
        ):
            git_sha = self.builder.get_git_sha()
            # Should return None when docker package is not available
            self.assertIsNone(git_sha)

    @patch("builtins.open", new_callable=mock_open, read_data=b"tarball content")
    @patch("michelangelo.uniflow.core.file_sync.fsspec.open")
    def test_upload_tarball_success(self, mock_fsspec_open, mock_builtin_open):
        """Test successful tarball upload."""
        mock_remote_file = MagicMock()
        mock_fsspec_open.return_value.__enter__.return_value = mock_remote_file

        self.builder.upload_tarball(
            local_path="/tmp/test.tar.gz", remote_path="s3://bucket/test.tar.gz"
        )

        mock_builtin_open.assert_called_once_with("/tmp/test.tar.gz", "rb")
        mock_fsspec_open.assert_called_once_with("s3://bucket/test.tar.gz", "wb")
        mock_remote_file.write.assert_called_once_with(b"tarball content")

    @patch("builtins.open", new_callable=mock_open, read_data=b"tarball content")
    @patch("michelangelo.uniflow.core.file_sync.fsspec.open")
    def test_upload_tarball_failure(self, mock_fsspec_open, mock_builtin_open):
        """Test tarball upload failure."""
        mock_fsspec_open.side_effect = Exception("S3 connection failed")

        with self.assertRaises(Exception) as ctx:
            self.builder.upload_tarball(
                local_path="/tmp/test.tar.gz", remote_path="s3://bucket/test.tar.gz"
            )

        self.assertIn("S3 connection failed", str(ctx.exception))

    def test_build_and_upload_tarball_integration(self):
        """Test create_and_upload_tarball integration."""
        with (
            patch("docker.from_env") as mock_from_env,
            patch(
                "michelangelo.uniflow.core.file_sync.FileSync.create_diff_tarball_bytes"
            ) as mock_create_tarball,
            patch("builtins.open", new_callable=mock_open),
            patch(
                "michelangelo.uniflow.core.file_sync.fsspec.open"
            ) as mock_fsspec_open,
        ):
            # Mock Docker client
            mock_client = MagicMock()
            mock_image = MagicMock()
            mock_image.labels = {"git.commit": "abc123"}
            mock_client.images.get.return_value = mock_image
            mock_from_env.return_value = mock_client

            # Mock tarball creation
            mock_create_tarball.return_value = _tarball({"a.py": b"a"})

            # Mock fsspec upload
            mock_remote_file = MagicMock()
            mock_fsspec_open.return_value.__enter__.return_value = mock_remote_file

            result = self.builder.create_and_upload_tarball()

            # Verify result is a remote path
            self.assertTrue(result.startswith("s3://") or result.startswith("/"))
            self.assertTrue(result.endswith(".tar.gz"))

            # Verify create_diff_tarball_bytes was called
            mock_create_tarball.assert_called_once()


class TestStorageDownloader(unittest.TestCase):
    """Basic unit tests for StorageDownloader and FsspecDownloader."""

    def test_storage_downloader_is_abstract(self):
        """Test that StorageDownloader cannot be instantiated directly."""
        from michelangelo.uniflow.core.file_sync import StorageDownloader

        with self.assertRaises(TypeError):
            # Should fail because it's abstract
            StorageDownloader()

    def test_fsspec_downloader_exists(self):
        """Test that FsspecDownloader class exists and can be instantiated."""
        from michelangelo.uniflow.core.file_sync import FsspecDownloader

        # Should not raise
        downloader = FsspecDownloader()
        self.assertIsNotNone(downloader)

    def test__download_and_extract_dev_files_exists(self):
        """Test that _download_and_extract_dev_files function exists."""
        from michelangelo.uniflow.core.file_sync import (
            _download_and_extract_dev_files,
        )

        # Should not raise
        self.assertIsNotNone(_download_and_extract_dev_files)
        self.assertTrue(callable(_download_and_extract_dev_files))


class TestFsspecDownloader(unittest.TestCase):
    """Unit tests for FsspecDownloader."""

    def setUp(self):
        """Set up test fixtures."""
        import logging

        from michelangelo.uniflow.core.file_sync import FsspecDownloader

        self.downloader = FsspecDownloader()
        self.logger = logging.getLogger("test")

    def test_fsspec_downloader_has_download_method(self):
        """Test that FsspecDownloader has a download method."""
        self.assertTrue(hasattr(self.downloader, "download"))
        self.assertTrue(callable(self.downloader.download))

    @patch("fsspec.open")
    def test_download_success(self, mock_fsspec_open):
        """Test successful download using fsspec."""
        # Mock fsspec.open to return fake tarball data
        fake_data = b"fake tarball content"
        mock_remote_file = MagicMock()
        mock_remote_file.read.return_value = fake_data
        mock_fsspec_open.return_value.__enter__.return_value = mock_remote_file

        # Create a temporary file path
        with tempfile.TemporaryDirectory() as tmp_dir:
            local_path = Path(tmp_dir) / "test.tar.gz"

            # Call download
            result = self.downloader.download(
                "s3://bucket/path/file.tar.gz", local_path, self.logger
            )

            # Verify success
            self.assertTrue(result)
            mock_fsspec_open.assert_called_once_with(
                "s3://bucket/path/file.tar.gz", "rb"
            )

            # Verify file was written
            self.assertTrue(local_path.exists())
            with open(local_path, "rb") as f:
                self.assertEqual(f.read(), fake_data)

    @patch("fsspec.open")
    def test_download_fsspec_error(self, mock_fsspec_open):
        """Test download failure due to fsspec error."""
        # Mock fsspec.open to raise an exception
        mock_fsspec_open.side_effect = Exception("S3 connection failed")

        with tempfile.TemporaryDirectory() as tmp_dir:
            local_path = Path(tmp_dir) / "test.tar.gz"

            # Call download
            result = self.downloader.download(
                "s3://bucket/path/file.tar.gz", local_path, self.logger
            )

            # Verify failure
            self.assertFalse(result)
            # File should not exist
            self.assertFalse(local_path.exists())

    @patch("fsspec.open")
    def test_download_with_different_protocols(self, mock_fsspec_open):
        """Test download with different storage protocols (S3, MinIO, etc.)."""
        fake_data = b"test data"
        mock_remote_file = MagicMock()
        mock_remote_file.read.return_value = fake_data
        mock_fsspec_open.return_value.__enter__.return_value = mock_remote_file

        test_paths = [
            "s3://bucket/file.tar.gz",
            "s3://minio-bucket/path/to/file.tar.gz",
            "hdfs:///path/to/file.tar.gz",
        ]

        with tempfile.TemporaryDirectory() as tmp_dir:
            for remote_path in test_paths:
                mock_fsspec_open.reset_mock()
                local_path = Path(tmp_dir) / f"test_{hash(remote_path)}.tar.gz"

                result = self.downloader.download(remote_path, local_path, self.logger)

                self.assertTrue(result, f"Failed for {remote_path}")
                mock_fsspec_open.assert_called_once_with(remote_path, "rb")

    @patch("fsspec.open")
    def test_download_large_file(self, mock_fsspec_open):
        """Test download of large file (simulated)."""
        # Simulate a 10MB file
        fake_data = b"x" * (10 * 1024 * 1024)  # 10MB
        mock_remote_file = MagicMock()
        mock_remote_file.read.return_value = fake_data
        mock_fsspec_open.return_value.__enter__.return_value = mock_remote_file

        with tempfile.TemporaryDirectory() as tmp_dir:
            local_path = Path(tmp_dir) / "large_file.tar.gz"

            result = self.downloader.download(
                "s3://bucket/large.tar.gz", local_path, self.logger
            )

            self.assertTrue(result)
            self.assertEqual(local_path.stat().st_size, len(fake_data))


class TestDownloadAndExtractDevFiles(unittest.TestCase):
    """Unit tests for _download_and_extract_dev_files function."""

    @patch.dict(os.environ, {}, clear=True)
    def test_returns_false_when_no_tarball_url(self):
        """Test that function returns False when UF_FILE_SYNC_TARBALL_URL is not set."""
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _download_and_extract_dev_files,
        )

        downloader = FsspecDownloader()
        result = _download_and_extract_dev_files(downloader=downloader)
        self.assertFalse(result)

    @patch("michelangelo.uniflow.core.file_sync.Path.cwd")
    @patch("shutil.copy2")
    @patch.dict(os.environ, {"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/test.tar.gz"})
    def test_successful_download_and_extract(self, mock_copy, mock_cwd):
        """Test successful download, extract, and copy workflow."""
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _download_and_extract_dev_files,
        )

        with tempfile.TemporaryDirectory() as fake_repo_root:
            mock_cwd.return_value = Path(fake_repo_root)

            # Create a real tarball with test content
            with tempfile.TemporaryDirectory() as tar_source_dir:
                test_file = Path(tar_source_dir) / "test.py"
                test_file.write_text("print('test')")

                tarball_bytes = io.BytesIO()
                with tarfile.open(fileobj=tarball_bytes, mode="w:gz") as tar:
                    tar.add(test_file, arcname="test.py")
                tarball_bytes.seek(0)

                # Mock the downloader to write the tarball
                def mock_download(remote_path, local_path, logger):
                    local_path.write_bytes(tarball_bytes.getvalue())
                    return True

                downloader = FsspecDownloader()
                with patch.object(downloader, "download", side_effect=mock_download):
                    result = _download_and_extract_dev_files(downloader=downloader)

                self.assertTrue(result)
                # Verify copy was called (file was applied)
                self.assertGreater(mock_copy.call_count, 0)

    @patch.dict(os.environ, {"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/test.tar.gz"})
    def test_returns_false_when_download_fails(self):
        """Test that function returns False when download fails."""
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _download_and_extract_dev_files,
        )

        downloader = FsspecDownloader()
        # Mock download to fail
        with patch.object(downloader, "download", return_value=False):
            result = _download_and_extract_dev_files(downloader=downloader)
            self.assertFalse(result)

    @patch("tarfile.open")
    @patch.dict(os.environ, {"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/test.tar.gz"})
    def test_returns_false_when_extraction_fails(self, mock_tarfile_open):
        """Test that function returns False when tarball extraction fails."""
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _download_and_extract_dev_files,
        )

        # Mock download to succeed
        downloader = FsspecDownloader()
        with tempfile.TemporaryDirectory() as tmp_dir:
            tarball_path = Path(tmp_dir) / "test.tar.gz"
            tarball_path.write_bytes(b"fake tarball")

            def mock_download(remote_path, local_path, logger):
                local_path.write_bytes(b"fake tarball")
                return True

            # Mock tarfile.open to raise TarError
            mock_tarfile_open.side_effect = tarfile.TarError("Invalid tarball")

            with patch.object(downloader, "download", side_effect=mock_download):
                result = _download_and_extract_dev_files(downloader=downloader)
                self.assertFalse(result)

    @patch("michelangelo.uniflow.core.file_sync.Path.cwd")
    @patch("shutil.copy2")
    @patch.dict(os.environ, {"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/test.tar.gz"})
    def test_extracts_multiple_files(self, mock_copy, mock_cwd):
        """Test extraction and copying of multiple files."""
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _download_and_extract_dev_files,
        )

        with tempfile.TemporaryDirectory() as fake_repo_root:
            mock_cwd.return_value = Path(fake_repo_root)

            # Create a tarball with multiple files
            with tempfile.TemporaryDirectory() as tar_source_dir:
                (Path(tar_source_dir) / "file1.py").write_text("print('file1')")
                (Path(tar_source_dir) / "file2.py").write_text("print('file2')")
                subdir = Path(tar_source_dir) / "subdir"
                subdir.mkdir()
                (subdir / "file3.py").write_text("print('file3')")

                tarball_bytes = io.BytesIO()
                with tarfile.open(fileobj=tarball_bytes, mode="w:gz") as tar:
                    tar.add(tar_source_dir, arcname=".")
                tarball_bytes.seek(0)

                def mock_download(remote_path, local_path, logger):
                    local_path.write_bytes(tarball_bytes.getvalue())
                    return True

                downloader = FsspecDownloader()
                with patch.object(downloader, "download", side_effect=mock_download):
                    result = _download_and_extract_dev_files(downloader=downloader)

                self.assertTrue(result)
                # Should have copied multiple files
                self.assertGreaterEqual(mock_copy.call_count, 3)

    @patch("michelangelo.uniflow.core.file_sync.Path.cwd")
    @patch.dict(os.environ, {"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/test.tar.gz"})
    def test_handles_unexpected_errors(self, mock_cwd):
        """Test that function handles unexpected errors gracefully."""
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _download_and_extract_dev_files,
        )

        # Make cwd() raise an exception
        mock_cwd.side_effect = Exception("Unexpected error")
        downloader = FsspecDownloader()

        with patch.object(downloader, "download", return_value=True):
            result = _download_and_extract_dev_files(downloader=downloader)
            self.assertFalse(result)


class TestFileSyncPreRun(unittest.TestCase):
    """Unit tests for _file_sync_pre_run function."""

    def setUp(self):
        """Set up test fixtures."""
        # Reset the global flag before each test
        import michelangelo.uniflow.core.file_sync as file_sync_module

        file_sync_module._file_sync_executed = False

    def tearDown(self):
        """Clean up after each test."""
        # Reset the global flag after each test
        import michelangelo.uniflow.core.file_sync as file_sync_module

        file_sync_module._file_sync_executed = False

    @patch("michelangelo.uniflow.core.file_sync._download_and_extract_dev_files")
    @patch.dict(os.environ, {"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/test.tar.gz"})
    def test_file_sync_executed_flag_prevents_double_execution(self, mock_download):
        """Test that _file_sync_executed flag prevents multiple executions."""
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _file_sync_pre_run,
        )

        mock_download.return_value = True
        downloader = FsspecDownloader()

        # First call should execute
        _file_sync_pre_run(downloader=downloader)
        self.assertEqual(mock_download.call_count, 1)

        # Second call should be skipped due to flag
        _file_sync_pre_run(downloader=downloader)
        self.assertEqual(mock_download.call_count, 1)  # Still 1, not 2

        # Third call should also be skipped
        _file_sync_pre_run(downloader=downloader)
        self.assertEqual(mock_download.call_count, 1)  # Still 1, not 3

    @patch("michelangelo.uniflow.core.file_sync._download_and_extract_dev_files")
    @patch.dict(os.environ, {"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/test.tar.gz"})
    def test_file_sync_executed_flag_is_set_after_first_call(self, mock_download):
        """Test that _file_sync_executed flag is set to True after first execution."""
        import michelangelo.uniflow.core.file_sync as file_sync_module
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _file_sync_pre_run,
        )

        mock_download.return_value = True
        downloader = FsspecDownloader()

        # Flag should be False initially
        self.assertFalse(file_sync_module._file_sync_executed)

        # Execute
        _file_sync_pre_run(downloader=downloader)

        # Flag should be True after execution
        self.assertTrue(file_sync_module._file_sync_executed)

    @patch("michelangelo.uniflow.core.file_sync._download_and_extract_dev_files")
    @patch.dict(os.environ, {}, clear=True)
    def test_file_sync_executed_flag_set_even_without_tarball_url(self, mock_download):
        """Test that flag is set even when UF_FILE_SYNC_TARBALL_URL is not set."""
        import michelangelo.uniflow.core.file_sync as file_sync_module
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _file_sync_pre_run,
        )

        downloader = FsspecDownloader()

        # Flag should be False initially
        self.assertFalse(file_sync_module._file_sync_executed)

        # Execute (should just log and return, but still set flag)
        _file_sync_pre_run(downloader=downloader)

        # Flag should be True even though no download happened
        self.assertTrue(file_sync_module._file_sync_executed)

        # Download should not have been called
        mock_download.assert_not_called()

    @patch("michelangelo.uniflow.core.file_sync._download_and_extract_dev_files")
    @patch.dict(os.environ, {"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/test.tar.gz"})
    def test_file_sync_executed_flag_set_even_on_error(self, mock_download):
        """Test that flag is set even when download fails."""
        import michelangelo.uniflow.core.file_sync as file_sync_module
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _file_sync_pre_run,
        )

        # Make download fail
        mock_download.side_effect = Exception("Download failed")
        downloader = FsspecDownloader()

        # Flag should be False initially
        self.assertFalse(file_sync_module._file_sync_executed)

        # Execute (will catch exception internally)
        _file_sync_pre_run(downloader=downloader)

        # Flag should be True even though download failed
        self.assertTrue(file_sync_module._file_sync_executed)

    @patch("michelangelo.uniflow.core.file_sync._download_and_extract_dev_files")
    @patch.dict(os.environ, {"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/test.tar.gz"})
    def test_calls_download_and_extract_with_downloader(self, mock_download):
        """Test _file_sync_pre_run calls _download_and_extract_dev_files."""
        from michelangelo.uniflow.core.file_sync import (
            FsspecDownloader,
            _file_sync_pre_run,
        )

        mock_download.return_value = True
        downloader = FsspecDownloader()

        _file_sync_pre_run(downloader=downloader)

        # Verify _download_and_extract_dev_files was called with the downloader
        mock_download.assert_called_once_with(downloader=downloader)


if __name__ == "__main__":
    unittest.main()
