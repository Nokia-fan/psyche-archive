"""
cli_visualizer.py - 精神分析智能体终端交互与全景仪表盘
可视化展示:
1. 驱力能量条 (Eros vs Thanatos) 与全局张力 U(t)
2. 超我严苛度 S(t) 与大他者凝视
3. 自我 (Ego) 40~70字电报体闪念与外部言说
4. 15-Token 尾部脉冲与两级慢通道结算详情
5. Token 消耗统计
"""
import sys
import os
import io
import time
from typing import Optional
from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator

# 设置 Windows 终端 UTF-8 编码兼容
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# ANSI 终端颜色代码
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"
C_RED = "\033[91m"
C_GREEN = "\033[92m"
C_YELLOW = "\033[93m"
C_BLUE = "\033[94m"
C_MAGENTA = "\033[95m"
C_CYAN = "\033[96m"
C_WHITE = "\033[97m"
BG_DARK = "\033[100m"

def render_bar(val: float, length: int = 14, color: str = C_CYAN) -> str:
    """渲染带颜色的数值能量条 [■■■■□□□□□□] 0.40"""
    clamped = max(0.0, min(1.0, val))
    filled = int(round(clamped * length))
    empty = length - filled
    bar_str = "■" * filled + "·" * empty
    return f"{color}{bar_str}{C_RESET} {val:.2f}"

class CLIVisualizer:
    def __init__(self, orchestrator: Orchestrator):
        self.orch = orchestrator

    def render_dashboard(self):
        """渲染精神动力学状态仪表盘"""
        id_st = self.orch.id_engine.state
        sup_st = self.orch.superego.state
        vault = self.orch.vault
        info = self.orch.last_round_info

        print(f"\n{C_BOLD}{C_BLUE}{'=' * 68}{C_RESET}")
        print(f"{C_BOLD}{C_WHITE} 【精神分析动力学仪表盘 (Psychoanalytic Dashboard)】 Round: {self.orch.round_count}{C_RESET}")
        print(f"{C_BLUE}{'=' * 68}{C_RESET}")

        # 1. 本我与死亡驱力能量条
        d = id_st.drives
        print(f"{C_BOLD}[本我驱力矩阵 (Id & Thanatos)]{C_RESET}")
        print(f"  生之驱力 · 联结欲 (eros_conn): {render_bar(d.eros_connection, color=C_GREEN)}")
        print(f"  生之驱力 · 探索欲 (eros_curi): {render_bar(d.eros_curiosity, color=C_CYAN)}")
        print(f"  破坏驱力 · 攻击欲 (aggression): {render_bar(d.aggression, color=C_RED)}")
        print(f"  死之驱力 · 强迫重复 (compulsion): {render_bar(d.thanatos_compulsion, color=C_MAGENTA)}")
        print(f"  死之驱力 · 涅槃解离 (nirvana)  : {render_bar(d.thanatos_nirvana, color=C_YELLOW)}")

        # 2. 全局张力与超我严苛度
        print(f"\n{C_BOLD}[能量与道德状态机]{C_RESET}")
        print(f"  全局精神张力 U(t) : {render_bar(id_st.total_tension, color=C_RED)}")
        print(f"  超我严苛度   S(t) : {render_bar(sup_st.severity, color=C_YELLOW)}  负罪感 G(t): {sup_st.guilt_tension:.2f}")

        # 3. 双层记忆与大他者账本
        total_q = vault.get_total_repressed_charge()
        print(f"\n{C_BOLD}[拓扑存储池]{C_RESET}")
        print(f"  前意识显性记忆: {len(vault.explicit_memories)} 条 | 潜意识压抑库: {len(vault.repressed_memories)} 条 (总电荷 Q={total_q:.2f}) | 大他者律令: {len(sup_st.laws)} 条")

        # 4. 特殊精神事件指示器
        badges = []
        if info.get("unconscious_triggered"):
            badges.append(f"{C_RED}[⚡ 无名情结共鸣]{C_RESET}")
        if info.get("trauma_flash"):
            badges.append(f"{C_MAGENTA}[⚠️ 创伤闪回]{C_RESET}")
        if info.get("repetition_compulsion_fired"):
            badges.append(f"{C_YELLOW}[🔄 强迫重复反刍]{C_RESET}")
        if info.get("dream_event"):
            badges.append(f"{C_CYAN}[🌙 休眠期梦境重组]{C_RESET}")
        if badges:
            print(f"  激活事件: {' '.join(badges)}")

        # 5. API 物理劫持参数与躯体标记
        hijack = info.get("hijacked_params", {})
        print(f"\n{C_BOLD}[本我对自我的物理劫持与体感]{C_RESET}")
        print(f"  劫持参数: temp={hijack.get('temperature', 0.7)}, max_tokens={hijack.get('max_tokens', 250)}, freq_penalty={hijack.get('frequency_penalty', 0.0)}")
        print(f"  躯体标记: {C_DIM}\"{info.get('somatic_marker', '')}\"{C_RESET}")
        print(f"  超我凝视: {C_YELLOW}[{info.get('gaze_level', '温和')}] {info.get('gaze_directive', '')}{C_RESET}")

        print(f"{C_BLUE}{'-' * 68}{C_RESET}")

    def render_ego_output(self, ego_output):
        """展示自我三段式结构与 Token 开销"""
        info = self.orch.last_round_info

        # 自我内心独白
        print(f"\n{C_BOLD}{C_MAGENTA}【自我 (Ego) 意识流闪念 <monologue> (40~70字)】{C_RESET}")
        print(f"{C_MAGENTA}  \"{ego_output.monologue}\"{C_RESET}")

        # 外部言说
        print(f"\n{C_BOLD}{C_GREEN}【对外言语输出 <speech>】{C_RESET}")
        print(f"{C_GREEN}  {ego_output.speech}{C_RESET}")

        # 工具与系统命令执行回显
        if ego_output.tool_call or ego_output.tool_result:
            t_call = ego_output.tool_call or {}
            t_res = ego_output.tool_result or {}
            t_name = t_call.get("name", t_res.get("tool", "tool"))
            t_params = t_call.get("params", {})
            status = t_res.get("status", "unknown")
            is_ok = t_res.get("success", False)
            st_color = C_GREEN if is_ok else C_RED
            print(f"\n{C_BOLD}{C_CYAN}【系统工具 / CMD 调度: {t_name}】{C_RESET} 状态: {st_color}{status.upper()}{C_RESET}")
            if t_params.get("cmd"):
                print(f"  {C_YELLOW}$ {t_params['cmd']}{C_RESET}")
            res_content = t_res.get("result", {})
            if isinstance(res_content, dict):
                stdout = res_content.get("stdout")
                stderr = res_content.get("stderr")
                err = res_content.get("error")
                if stdout:
                    print(f"  {C_DIM}--- STDOUT ---{C_RESET}")
                    for line in stdout.splitlines()[:25]:
                        print(f"  {line}")
                if stderr:
                    print(f"  {C_RED}--- STDERR ---{C_RESET}\n  {stderr}")
                if err:
                    print(f"  {C_RED}错误信息: {err}{C_RESET}")
            else:
                print(f"  {res_content}")

        # 结构化现实决策信息
        if ego_output.decision:
            d = ego_output.decision
            ev_str = f", 引用证据: {d.evidence_ids}" if d.evidence_ids else ""
            print(f"\n{C_BOLD}{C_BLUE}【结构化现实决策】{C_RESET} 意图: {C_BOLD}{d.intent.value.upper()}{C_RESET}{ev_str}")
            if d.reasoning:
                print(f"  决策理据: {d.reasoning}")
            if d.pending_question:
                print(f"  {C_YELLOW}待核查问题: {d.pending_question}{C_RESET}")

        # 尾部脉冲标签
        p = ego_output.pulse
        print(f"\n{C_DIM}【15-Token 尾部脉冲标签】{C_RESET}")
        print(f"  <pulse catharsis=\"{p.catharsis}\" delta=\"{p.delta}\" repress=\"{p.repress}\" law_hint=\"{p.law_hint}\"/>")

        # 慢通道结算指示
        if info.get("meta_triggered"):
            meta = info.get("meta_output")
            print(f"{C_YELLOW}  -> 二级慢通道 Meta-LLM 唤醒结算 (消耗 Tokens: {meta.tokens_used if meta else 0}){C_RESET}")
            if meta and meta.repressed_trauma:
                print(f"     * 压抑创伤写入潜意识: \"{meta.repressed_trauma}\"")
            if meta and meta.new_big_other_law:
                print(f"     * 内化大他者新律令: \"{meta.new_big_other_law}\"")
        else:
            print(f"{C_DIM}  -> 一级纯程序结算: 0 Token (三因子赫布律更新 W 矩阵 + 超我严苛度寄生增长){C_RESET}")

        # Token 消耗统计
        print(f"\n{C_DIM}【Token 计费监控】本轮消耗: {info.get('round_tokens', 0)} Tokens | 累计总消耗: {self.orch.total_tokens_used} Tokens{C_RESET}")
        print(f"{C_BLUE}{'=' * 68}{C_RESET}\n")

    def run_interactive(self):
        """启动交互式循环控制台 (升级为全功能 PsycheCLI)"""
        from api import PsycheAgentAPI
        from cli import PsycheCLI, LocalPsycheClient
        agent_api = PsycheAgentAPI(self.orch)
        client = LocalPsycheClient(agent_api=agent_api)
        cli = PsycheCLI(client=client, is_remote=False)
        cli.run_interactive()

def main():
    llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
    dyn_cfg = DynamicHyperparams()
    orch = Orchestrator(dyn_params=dyn_cfg, llm_config=llm_cfg)
    cli = CLIVisualizer(orchestrator=orch)
    cli.run_interactive()

if __name__ == "__main__":
    main()
