# RUN: %{python} %s
# UNSUPPORTED: system-windows

"""Tests for automatic worker counts under CPU affinity and cgroup limits."""

import os
import pathlib
import unittest
from unittest.mock import patch

import lit.cl_arguments
import lit.util


class CpuCountTests(unittest.TestCase):
    def count(self, files, membership="0::/pod/worker", affinity=192):
        files = {"/proc/self/cgroup": membership, **files}

        def read(path):
            if str(path) not in files:
                raise FileNotFoundError(str(path))
            value = files[str(path)]
            if isinstance(value, OSError):
                raise value
            return value

        with (
            patch("lit.util.sys.platform", "linux"),
            patch("os.sched_getaffinity", return_value=range(affinity), create=True),
            patch.object(pathlib.Path, "read_text", read),
        ):
            return lit.util.usable_core_count()

    def test_quotas(self):
        for quota, expected in [
            ("4000000 100000", 40),
            ("max 100000", 192),
            ("250000 100000", 2),
            ("50000 100000", 1),
            ("0 100000", 192),
            ("100000 0", 192),
            ("garbage", 192),
            ("", 192),
        ]:
            with self.subTest(quota=quota):
                self.assertEqual(
                    self.count({"/sys/fs/cgroup/pod/worker/cpu.max": quota}), expected
                )

    def test_ancestors_and_affinity(self):
        files = {
            "/sys/fs/cgroup/pod/worker/cpu.max": "4000000 100000",
            "/sys/fs/cgroup/pod/cpu.max": "800000 100000",
        }
        self.assertEqual(self.count(files), 8)
        self.assertEqual(self.count(files, affinity=4), 4)
        files["/sys/fs/cgroup/pod/worker/cpu.max"] = "max 100000"
        self.assertEqual(self.count(files), 8)

    def test_namespace_root(self):
        self.assertEqual(
            self.count({"/sys/fs/cgroup/cpu.max": "4000000 100000"}, membership="0::/"),
            40,
        )

    def test_v1_fallback(self):
        self.assertEqual(
            self.count(
                {"/sys/fs/cgroup/cpu/cpu.cfs_quota_us": "100000"},
                membership="2:cpu,cpuacct:/pod/worker",
            ),
            192,
        )

    def test_unavailable_files(self):
        for files in [
            {},
            {"/proc/self/cgroup": PermissionError()},
            {"/sys/fs/cgroup/pod/worker/cpu.max": PermissionError()},
        ]:
            with self.subTest(files=files):
                self.assertEqual(self.count(files), 192)

    def test_malformed_proc_files(self):
        self.assertEqual(self.count({}, membership="invalid"), 192)
        self.assertEqual(self.count({}, membership="0::relative"), 192)
        # Never follow a namespace-relative path outside the cgroup mount.
        self.assertEqual(
            self.count({"/sys/cpu.max": "100000 100000"}, membership="0::/../../"),
            192,
        )

    def test_non_linux_and_cpu_count_fallback(self):
        with (
            patch("lit.util.sys.platform", "darwin"),
            patch("os.sched_getaffinity", side_effect=AttributeError, create=True),
            patch("os.cpu_count", return_value=None),
            patch.object(pathlib.Path, "read_text") as read,
        ):
            self.assertEqual(lit.util.usable_core_count(), 1)
            read.assert_not_called()

    def test_explicit_worker_overrides(self):
        with (
            patch("lit.util.usable_core_count", return_value=40),
            patch.dict(os.environ, {}, clear=True),
            patch("sys.argv", ["lit", "tests"]),
        ):
            self.assertEqual(lit.cl_arguments.parse_args().workers, 40)
            with patch.dict(os.environ, {"LIT_MAX_WORKERS": "64"}):
                self.assertEqual(lit.cl_arguments.parse_args().workers, 64)
                with patch("sys.argv", ["lit", "-j", "96", "tests"]):
                    self.assertEqual(lit.cl_arguments.parse_args().workers, 96)


if __name__ == "__main__":
    unittest.main()
