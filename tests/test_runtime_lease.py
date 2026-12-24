"""OS-backed ownership checks using temporary run roots only."""
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from api import PsycheAgentAPI
from psyche.runtime_lease import RuntimeLease


def _compete_for_lease(run_root, logs_dir, barrier, release, results, instance):
    barrier.wait(10)
    lease = None
    try:
        lease = RuntimeLease(run_root, logs_dir, instance)
        results.put((instance, True))
        release.wait(10)
    except (RuntimeError, PermissionError):
        results.put((instance, False))
    finally:
        if lease is not None:
            lease.close()


def _exit_while_owner(run_root, logs_dir, connection):
    try:
        RuntimeLease(run_root, logs_dir, "abrupt-owner")
        connection.send_bytes(b"acquired")
        os._exit(0)
    except BaseException:
        connection.send_bytes(b"failed")
        os._exit(2)


class RuntimeLeaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="psyche-runtime-lease-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def make_run(self, name="run"):
        root = self.base / name
        root.mkdir()
        logs = root / "logs"
        logs.mkdir()
        return root, logs

    def test_same_run_root_rejects_second_api_before_database_open_and_reopens_after_close(self):
        root, _ = self.make_run()
        config = root / "config" / "psyche_config.json"
        config.parent.mkdir()
        config.write_text(json.dumps({"llm": {"run_mode": "disabled"}}), encoding="utf-8")
        owner = PsycheAgentAPI(run_root=str(root), instance_id="owner", auto_load=False)
        self.addCleanup(owner.close)

        with patch("psyche.persistence.PsycheDatabase.__init__", autospec=True) as db_init:
            with self.assertRaises(RuntimeError):
                PsycheAgentAPI(run_root=str(root), instance_id="contender", auto_load=False)
            db_init.assert_not_called()

        owner.close()
        reopened = PsycheAgentAPI(run_root=str(root), instance_id="reopened", auto_load=False)
        self.addCleanup(reopened.close)
        self.assertEqual(Path(reopened.orchestrator.db.db_path).parent, root / "db")

    def test_two_os_processes_competing_for_one_lock_have_one_winner(self):
        root, logs = self.make_run()
        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(2)
        release = context.Event()
        results = context.Queue()
        children = [context.Process(
            target=_compete_for_lease,
            args=(str(root), str(logs), barrier, release, results, f"child-{i}"),
        ) for i in range(2)]
        for child in children:
            child.start()
        try:
            outcomes = [results.get(timeout=20) for _ in children]
            self.assertEqual(sum(1 for _, won in outcomes if won), 1, outcomes)
        finally:
            release.set()
            for child in children:
                child.join(10)
                if child.is_alive():
                    child.terminate()
                    child.join(5)
            results.close()
            results.join_thread()
        self.assertTrue(all(child.exitcode == 0 for child in children), [c.exitcode for c in children])

    def test_os_releases_lock_after_owner_process_exits_abruptly(self):
        root, logs = self.make_run()
        context = multiprocessing.get_context("spawn")
        receive, send = context.Pipe(duplex=False)
        child = context.Process(target=_exit_while_owner, args=(str(root), str(logs), send))
        child.start()
        send.close()
        try:
            self.assertEqual(receive.recv_bytes(), b"acquired")
        finally:
            receive.close()
        child.join(10)
        self.assertEqual(child.exitcode, 0)
        successor = RuntimeLease(root, logs, "successor")
        successor.close()

    @unittest.skipUnless(os.name == "nt", "Windows junction behavior is platform-specific")
    def test_junction_escape_is_rejected(self):
        root, _ = self.make_run()
        outside = self.base / "outside-logs"
        outside.mkdir()
        junction = root / "logs-junction"
        result = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(junction), str(outside)],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0 or not junction.exists():
            self.skipTest("could not create a temporary junction: " + result.stderr.strip())
        self.addCleanup(lambda: os.rmdir(junction) if junction.exists() else None)
        with self.assertRaises(PermissionError):
            RuntimeLease(root, junction, "junction-escape")
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
