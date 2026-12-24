"""Server ownership and handler binding checks with fixture APIs only."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import socket
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import server as server_module


class FixtureAPI:
    def __init__(self, label):
        self.label = label
        self.closed = Mock(name=f"{label}.close")
        self.poll_heartbeat = Mock(name=f"{label}.poll_heartbeat")
        self.tick_proactive_tasks = Mock(name=f"{label}.tick_proactive_tasks")
        self.initialize_qq_inbox = Mock(name=f"{label}.initialize_qq_inbox")
        self.orchestrator = SimpleNamespace(
            start_background_workers=Mock(name=f"{label}.start_background_workers"),
            deliberation_worker=None,
            heartbeat=SimpleNamespace(runtime=None),
        )

    def close(self):
        self.closed()


class FixtureHTTPServer:
    instances = []

    def __init__(self, address, handler_class):
        self.address = address
        self.RequestHandlerClass = handler_class
        self.server_port = address[1] or 43210
        self.daemon_threads = False
        self.closed = False
        self.__class__.instances.append(self)

    def serve_forever(self):
        raise KeyboardInterrupt()

    def server_close(self):
        self.closed = True


class ServerInstanceLifecycleTests(unittest.TestCase):
    def setUp(self):
        FixtureHTTPServer.instances.clear()

    @staticmethod
    def api_factory(api):
        return patch.object(server_module, "PsycheAgentAPI", return_value=api)

    def test_bind_failure_closes_the_fixture_api(self):
        api = FixtureAPI("bind-failure")
        occupied = socket.socket()
        self.addCleanup(occupied.close)
        occupied.bind(("127.0.0.1", 0))
        port = occupied.getsockname()[1]

        with self.api_factory(api), self.assertRaises(OSError):
            server_module.run_server(
                host="127.0.0.1", port=port, auto_open=False,
                run_root=Path("fixture-run-root"), instance_id="bind-failure",
            )
        api.closed.assert_called_once_with()

    def test_consecutive_servers_get_distinct_real_handler_subclasses_and_api_bindings(self):
        first = FixtureAPI("first")
        second = FixtureAPI("second")
        with patch.object(server_module, "ThreadingHTTPServer", FixtureHTTPServer):
            with self.api_factory(first):
                server_module.run_server(run_root="fixture-root-1", instance_id="first", auto_open=False)
            with self.api_factory(second):
                server_module.run_server(run_root="fixture-root-2", instance_id="second", auto_open=False)

        self.assertEqual(len(FixtureHTTPServer.instances), 2)
        server1, server2 = FixtureHTTPServer.instances
        handler1 = server1.RequestHandlerClass
        handler2 = server2.RequestHandlerClass
        self.assertIsNot(handler1, handler2)
        self.assertTrue(issubclass(handler1, server_module.PsycheRequestHandler))
        self.assertTrue(issubclass(handler2, server_module.PsycheRequestHandler))
        self.assertIs(handler1.agent_api, first)
        self.assertIs(handler2.agent_api, second)
        self.assertTrue(server1.closed)
        self.assertTrue(server2.closed)
        first.closed.assert_called_once_with()
        second.closed.assert_called_once_with()

    def test_keyboard_interrupt_stops_heartbeat_before_api_close(self):
        api = FixtureAPI("keyboard-stop")
        with self.api_factory(api), patch.object(server_module, "ThreadingHTTPServer", FixtureHTTPServer):
            server_module.run_server(run_root="fixture-root", instance_id="keyboard", auto_open=False)

        api.poll_heartbeat.assert_not_called()
        api.tick_proactive_tasks.assert_not_called()
        api.closed.assert_called_once_with()
        self.assertTrue(FixtureHTTPServer.instances[-1].closed)


if __name__ == "__main__":
    unittest.main()
