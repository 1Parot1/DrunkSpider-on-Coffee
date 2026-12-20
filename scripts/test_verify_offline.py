import os
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from scripts.verify_offline import (
    ROOT,
    main,
    network_namespace_wrapper,
    resolve_rust_binary,
    verify_offline,
)


class OfflineVerificationTests(unittest.TestCase):
    def test_resolve_rust_binary_requires_or_finds_binary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / "drunkspider"
            binary.write_bytes(b"binary")
            self.assertEqual(resolve_rust_binary(binary), binary.resolve())

    def test_verify_offline_rejects_missing_required_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(ValueError):
                verify_offline(
                    Path(temporary) / "missing-python.py",
                    Path(temporary) / "missing-rust",
                    Path(temporary) / "missing.dso",
                )

    def test_verify_offline_uses_invoking_python_interpreter(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            python_cli = directory / "drunkspider.py"
            rust_binary = directory / "drunkspider"
            source = directory / "hello.dso"
            python_cli.touch()
            rust_binary.touch()
            source.touch()

            with unittest.mock.patch(
                "scripts.verify_offline.sys.executable",
                "/selected/python",
            ), unittest.mock.patch("scripts.verify_offline.run") as run:
                verify_offline(python_cli, rust_binary, source)

            self.assertEqual(
                run.call_args_list[0].args[0][:2],
                ["/selected/python", str(python_cli.resolve())],
            )

    def test_verify_offline_invokes_both_clis_through_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            python_cli = directory / "drunkspider.py"
            rust_binary = directory / "drunkspider"
            source = directory / "hello.dso"
            python_cli.touch()
            rust_binary.touch()
            source.touch()

            with unittest.mock.patch("scripts.verify_offline.run") as run:
                verify_offline(python_cli, rust_binary, source)

            commands = [call.args[0] for call in run.call_args_list]
            python_link_commands = [
                command
                for command in commands
                if len(command) > 1 and "cli-links/drunkspider.py" in command[1]
            ]
            rust_link_commands = [
                command
                for command in commands
                if command and "cli-links/drunkspider" in command[0]
            ]
            self.assertEqual(len(python_link_commands), 3)
            self.assertEqual(len(rust_link_commands), 3)
            for commands_for_link in (python_link_commands, rust_link_commands):
                self.assertEqual(
                    [
                        next(
                            argument
                            for argument in command
                            if argument in {"--version", "check", "run"}
                        )
                        for command in commands_for_link
                    ],
                    ["--version", "check", "run"],
                )

    def test_network_namespace_wrapper_returns_only_when_supported(self) -> None:
        from scripts.verify_offline import network_namespace_wrapper
        wrapper = network_namespace_wrapper()
        if wrapper is not None:
            self.assertEqual(wrapper[-1], "--")

    def test_network_namespace_is_required_when_requested(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            rust = directory / "drunkspider"
            rust.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            rust.chmod(0o755)
            python_cli = directory / "drunkspider.py"
            python_cli.write_text("print('ok')\n", encoding="utf-8")
            source = directory / "hello.dso"
            source.write_text("[☕ = 0]\n[start]→[end]\n", encoding="utf-8")
            with unittest.mock.patch("scripts.verify_offline.shutil.which", side_effect=lambda name: None if name == "unshare" else "/usr/bin/python3"):
                with self.assertRaisesRegex(RuntimeError, "unshare was not found"):
                    verify_offline(python_cli, rust, source, network_isolated=True)

    def test_network_namespace_probe_rejection_is_not_success(self) -> None:
        import subprocess
        with unittest.mock.patch("scripts.verify_offline.shutil.which", return_value="/usr/bin/unshare"), \
             unittest.mock.patch("scripts.verify_offline.subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "Operation not permitted\n")):
            with self.assertRaisesRegex(RuntimeError, "probe was rejected"):
                network_namespace_wrapper()

    def test_network_namespace_probe_timeout_is_not_success(self) -> None:
        import subprocess
        with unittest.mock.patch("scripts.verify_offline.shutil.which", return_value="/usr/bin/unshare"), \
             unittest.mock.patch("scripts.verify_offline.subprocess.run", side_effect=subprocess.TimeoutExpired(["unshare"], 5)):
            with self.assertRaisesRegex(RuntimeError, "probe timed out"):
                network_namespace_wrapper()

    def test_resolve_rust_binary_rejects_missing_explicit_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / "missing"
            with self.assertRaises(ValueError):
                resolve_rust_binary(binary)

    def test_main_forwards_display_source(self) -> None:
        rust_binary = Path("/tmp/drunkspider-rust")
        display_source = Path("/tmp/display-sample.dso")
        with unittest.mock.patch(
            "sys.argv",
            [
                "verify_offline.py",
                "--rust-binary",
                str(rust_binary),
                "--display-source",
                str(display_source),
            ],
        ), unittest.mock.patch(
            "scripts.verify_offline.resolve_rust_binary",
            return_value=rust_binary,
        ), unittest.mock.patch(
            "scripts.verify_offline.verify_offline",
        ) as verify:
            self.assertEqual(main(), 0)

        verify.assert_called_once_with(
            ROOT / "drunkspider-prototype" / "drunkspider.py",
            rust_binary,
            ROOT / "compat-tests" / "materials" / "hello.dso",
            False,
            display_source,
        )


if __name__ == "__main__":
    unittest.main()
