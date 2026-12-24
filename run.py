"""
run.py - 精神分析认知智能体一键启动入口
用法:
  python run.py                     # 默认启动本地免 Key Mock 模式终端
  python run.py --mode openai       # 启动 OpenAI 兼容端点模式
  python run.py --mode gemini       # 启动 Google Gemini 端点模式
  python run.py --test              # 运行全部检查点单元测试套件
"""
import sys
import os
import argparse

# 兼容终端 UTF-8 输出
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from cli_visualizer import CLIVisualizer

def main():
    parser = argparse.ArgumentParser(description="Id-Ego-Superego Psychoanalytic Cognitive Agent")
    parser.add_argument("--mode", type=str, choices=["mock", "openai", "gemini"], default="mock", help="运行模式")
    parser.add_argument("--test", action="store_true", help="执行全部检查点单元测试")
    parser.add_argument("--server", "-s", action="store_true", help="启动本地 Web 调试控制台与 REST API")
    parser.add_argument("--runtime", "-r", action="store_true", help="启动电脑执行层 (Computer Runtime) 服务与 Web UI")
    parser.add_argument("--runtime-port", type=int, default=8765, help="电脑执行层端口 (默认 8765)")
    parser.add_argument("--port", type=int, default=8000, help="Web 调试控制台端口 (默认 8000)")
    parser.add_argument("--cli", action="store_true", help="启动全功能心智命令行终端 (默认)")
    parser.add_argument("--speaker", type=str, default="Lu", help="交互发言人身份")
    parser.add_argument("--local", action="store_true", help="强制使用本地免网模式，不连接 HTTP 端口")
    args = parser.parse_args()

    if args.runtime:
        from computer_runtime.server import serve
        server = serve(
            workspace="./runtime_workspace",
            data_dir="./runtime_data",
            port=args.runtime_port
        )
        try:
            server.httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n[Computer Runtime] 正在退出...")
            server.stop_backends()
            server.httpd.server_close()
        return

    if args.server:
        from server import run_server
        run_server(port=args.port)
        return

    if args.test:
        from tests.test_step1 import run_step1_tests
        from tests.test_step2 import run_step2_tests
        from tests.test_step3 import run_step3_tests
        from tests.test_step4 import run_step4_tests
        from tests.test_api import run_api_tests
        from tests.test_adaptive_engine import run_adaptive_tests
        from tests.test_fix_upgrade import run_fix_upgrade_tests
        from tests.test_v2_verification import run_all_v2_tests
        from tests.test_v3_embodied_verification import run_all_v3_tests
        import unittest
        from tests import test_computer_runtime

        print("\n" + "=" * 60)
        print(">>> 正在执行全套 Step 1~4、API、自适应、修复、v2.0、v3.0 具身及 Computer Runtime 验收测试 <<<")
        print("=" * 60 + "\n")
        run_step1_tests()
        run_step2_tests()
        run_step3_tests()
        run_step4_tests()
        run_api_tests()
        run_adaptive_tests()
        run_fix_upgrade_tests()
        run_all_v2_tests()
        run_all_v3_tests()

        suite = unittest.TestLoader().loadTestsFromModule(test_computer_runtime)
        runner = unittest.TextTestRunner(verbosity=2)
        res = runner.run(suite)
        if not res.wasSuccessful():
            sys.exit(1)

        print("\n🎉 [ALL PASSED] 所有 Step 检查点、v2.0/v3.0 具身及 Computer Runtime 验收测试全部通过！系统稳健就绪！\n")
        return

    from cli import PsycheCLI, create_client
    server_url = f"http://127.0.0.1:{args.port}"
    client, is_remote, s_url = create_client(server_url=server_url, force_local=args.local, run_mode=args.mode)
    cli = PsycheCLI(client=client, is_remote=is_remote, server_url=s_url)
    cli.current_speaker = args.speaker
    cli.run_interactive()

if __name__ == "__main__":
    main()
