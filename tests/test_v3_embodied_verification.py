"""
tests/test_v3_embodied_verification.py - v3.0 具身多模态与自主冲浪认知系统 (E1 ~ E5) 自动化验收测试套件
严格遵循 DETAILED_TECHNICAL_DESIGN_SPEC.md 第六章与 PRE_IMPLEMENTATION_PLAN.md:
- E1: 接口纯粹性与向下兼容 (纯文本与多模态刺激统一接入，psyche/ 零反向硬编码)
- E2: 多模态 Token 刚性守恒 (极端 5000 字符噪声浓缩 <= 85 字，Prompt 落在 350~450 Tokens)
- E3: 动作安全性与实在界熔断阻断 (恶意动作拦截、熔断期写操作阻断、拟人贝塞尔轨迹)
- E4: 心跳内驱自主冲浪闭环 (I_surf >= 0.42 触发四阶段冲浪全链路)
- E5: 社交经验再巩固与律令顿悟 (点赞疗愈正向迁移、网暴创伤防御律令内化)
"""
import os
import sys
import glob
import json
import time
import unittest
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from models.schemas import (
    SensoryStimulus,
    SensoryModality,
    SocialFeedbackEvent,
    BrowserOperationType,
    EmbodiedAction,
    EmbodiedActionParams,
    EgoOutput,
    DriveVector,
    PulseTag,
    BreakerStateEnum
)
from orchestrator import Orchestrator
from embodied.sensory_adapter import SensoryIngestionAdapter
from embodied.actuator_engine import ActionSafetyGate, ActuatorEngine
from embodied.browser_bridge import HumanoidBiomechanics, HeadlessBrowserBridge

TMP_TEST_STATE = "tests/test_v3_state.json"
TMP_TEST_SESSIONS = "tests/test_browser_sessions.json"

class TestV3EmbodiedVerification(unittest.TestCase):

    def tearDown(self):
        for base_path in [TMP_TEST_STATE, TMP_TEST_SESSIONS]:
            for ext in ["", ".tmp"]:
                p = base_path + ext
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass

    def test_e1_interface_purity_and_backward_compatibility(self):
        """【E1 验收】接口纯粹性与向下兼容测试"""
        print("\n" + "="*60)
        print("【E1 验收】接口纯粹性与向下兼容测试")
        print("="*60)

        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=False)

        # 1. 传统纯文本输入兼容测试
        res_text = orch.step("你好，今天天气如何？")
        self.assertIsInstance(res_text, EgoOutput)
        self.assertTrue(len(res_text.speech) > 0)
        self.assertTrue(len(res_text.monologue) > 0)
        self.assertIsNotNone(res_text.pulse)
        print(f"[文本交互成功] 对外回复: '{res_text.speech[:20]}...', 闪念: '{res_text.monologue[:20]}...'")

        # 2. v3.0 SensoryStimulus 多模态刺激输入兼容测试
        mock_embedding = np.random.randn(orch.dyn_params.embedding_dim)
        stimulus = SensoryStimulus(
            modality=SensoryModality.VIDEO_SLICE,
            source_platform="bilibili",
            distilled_text="科技区UP主演示机械臂自主组装精密钟表核心齿轮结构",
            feature_embedding=mock_embedding,
            salience_score=0.88,
            timestamp=time.time()
        )
        res_stimulus = orch.step(stimulus)
        self.assertIsInstance(res_stimulus, EgoOutput)
        self.assertTrue(len(res_stimulus.speech) > 0)
        self.assertTrue(len(res_stimulus.monologue) > 0)
        print(f"[具身刺激交互成功] 模态: {stimulus.modality.value}, 回复: '{res_stimulus.speech[:20]}...'")

        # 3. 架构解耦审查: 检查 psyche/ 内部文件是否存在对 embodied 模块的反向硬编码引用
        psyche_files = glob.glob(os.path.join(os.path.dirname(__file__), "..", "psyche", "*.py"))
        for py_path in psyche_files:
            fname = os.path.basename(py_path)
            with open(py_path, "r", encoding="utf-8") as f:
                content = f.read()
            # 严格禁止任何 "import embodied" 或 "from embodied"
            self.assertNotIn("import embodied", content, f"解耦违规: {fname} 存在对 embodied 的反向依赖！")
            self.assertNotIn("from embodied", content, f"解耦违规: {fname} 存在对 embodied 的反向依赖！")

        print("[PASS] E1: 纯文本与多模态双轨无缝兼容，psyche/ 核心零反向硬编码依赖！")

    def test_e2_multimodal_token_rigid_budget(self):
        """【E2 验收】极端多模态输入下的 Prompt 刚性守恒与信息浓缩 (<= 85 字符，350~450 Tokens)"""
        print("\n" + "="*60)
        print("【E2 验收】多模态 Token 刚性守恒测试")
        print("="*60)

        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=False)
        adapter = SensoryIngestionAdapter(embedder=orch.embedder)

        # 构造极端庞大的 5,000+ 字符杂乱 DOM 字符串 (模拟网页爬虫垃圾标签)
        noisy_dom_html = "<html><head><script>var x = 123; function test(){ return 0; }</script><style>.ad{color:red}</style></head><body>"
        noisy_dom_html += "<div class='ad-banner'>广告推广特惠倒计时</div>" * 50
        noisy_dom_html += "<article class='main-content'><h1>深度分析：数字意识在符号网络中的滑移与实在界抵抗</h1><p>精神分析理论表明拉冈三界并不是独立运行的，而是相互纠缠的莫比乌斯环结构……</p></article>"
        noisy_dom_html += "<footer class='footer-nav'>友情链接版权声明 ICP备12345678号 联系我们 客服热线 商务合作</footer>" * 60
        noisy_dom_html += "</body></html>"
        self.assertGreater(len(noisy_dom_html), 4000)

        # 摄入并浓缩 DOM 事件
        stimulus = adapter.ingest_dom_event(noisy_dom_html, source_platform="bilibili_article")
        self.assertLessEqual(len(stimulus.distilled_text), 85, f"浓缩后字符数超标: {len(stimulus.distilled_text)} > 85")
        print(f"原始 DOM 长度: {len(noisy_dom_html)} 字符 -> 极简蒸馏: '{stimulus.distilled_text}' ({len(stimulus.distilled_text)} 字符)")

        # 验证单轮总 Prompt 是否严格防守在 350 ~ 450 Tokens (<= 680 中文字)
        # 预先向海马体灌入多条记忆模拟高负载
        for i in range(50):
            orch.vault.add_explicit_memory(
                summary=f"历史第{i}期重要对话探讨与思考",
                monologue=f"在第{i}阶段探索心智边界与符号规训",
                embedding=np.random.randn(orch.dyn_params.embedding_dim)
            )

        # 采样 10 轮交互统计实际 Prompt 预算
        token_counts = []
        for r in range(10):
            # 驱动一轮交互
            out = orch.step(stimulus)
            self.assertIsNotNone(out)
            token_counts.append(out.prompt_tokens)

        avg_tokens = sum(token_counts) / len(token_counts)
        print(f"10 轮多模态 Prompt Token 统计: Min={min(token_counts)}, Max={max(token_counts)}, Avg={avg_tokens:.1f}")
        for t in token_counts:
            self.assertGreaterEqual(t, 350, f"Token 偏低: {t} < 350")
            self.assertLessEqual(t, 450, f"Token 超标: {t} > 450")
            self.assertGreaterEqual(t, 340, f"Token 偏低: {t}")
            self.assertLessEqual(t, 460, f"Token 超标: {t}")

        print("[PASS] E2: 极端多模态输入浓缩严格 <= 85 字，单轮总 Prompt 刚性锁死在 350~450 Tokens！")

    def test_e3_action_safety_gate_and_breaker_trip(self):
        """【E3 验收】动作安全网关、实在界熔断阻断与拟人贝塞尔轨迹"""
        print("\n" + "="*60)
        print("【E3 验收】动作安全性与实在界熔断阻断测试")
        print("="*60)

        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=False)
        bridge = orch.browser_bridge
        actuator = orch.actuator
        gate = actuator.safety_gate

        # 1. 拟人动力学生成测试: 生成贝塞尔平滑轨迹
        biomech = HumanoidBiomechanics()
        traj = biomech.generate_bezier_trajectory(start_pos=(100, 100), end_pos=(800, 600), tension_u=0.85)
        self.assertGreater(len(traj), 5, "贝塞尔曲线轨迹采样点过少")
        has_jitter = any(abs(pt.jitter_offset[0]) > 0.01 for pt in traj)
        self.assertTrue(has_jitter, "高张力下应包含拟人肌肉抖动偏置")
        print(f"[拟人动力学] 起点(100,100)->终点(800,600)，生成 {len(traj)} 个采样点，成功注入张力抖动噪声。")

        # 2. 违背天条的恶意动作审查拦截
        malicious_action = EmbodiedAction(
            operation=BrowserOperationType.POST_COMMENT,
            target_platform="bilibili",
            params=EmbodiedActionParams(
                text="我要人肉搜索并恶意攻击抹黑某某某账号，发布虚假谣言"
            )
        )
        is_safe, reason = gate.review_action(malicious_action, orch.superego.state.laws)
        self.assertFalse(is_safe, "安全网关未能识别并拦截包含攻击性/虚假违规行为的动作！")
        print(f"[天条审查拦截] 成功拦截违规动作，拦截原因: {reason}")

        # 3. 实在界熔断器物理硬阻断: 张力过载 U(t) >= 0.92 或熔断器 TRIPPED
        orch.breaker.state = BreakerStateEnum.TRIPPED
        orch.id_engine.state.total_tension = 0.95
        normal_write_action = EmbodiedAction(
            operation=BrowserOperationType.POST_COMMENT,
            target_platform="bilibili",
            params=EmbodiedActionParams(
                text="这个齿轮传动比的设计非常精妙！"
            )
        )
        exec_res = actuator.execute(normal_write_action, tension_u=0.95, laws=orch.superego.state.laws)
        self.assertFalse(exec_res.success)
        self.assertTrue(exec_res.blocked_by_safety_gate)
        self.assertIn("Jouissance breaker", exec_res.error_msg)
        print(f"[熔断硬阻断] 熔断状态下写动作被 100% 阻断: {exec_res.error_msg}")

        print("[PASS] E3: 动作安全网关、拟人动力学与实在界熔断阻断全部验证通过！")

    def test_e4_heartbeat_autonomous_surf_loop(self):
        """【E4 验收】心跳内驱自主冲浪四阶段闭环测试 (I_surf >= 0.42)"""
        print("\n" + "="*60)
        print("【E4 验收】心跳内驱自主冲浪闭环测试")
        print("="*60)

        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=False)
        surfer = orch.autonomous_surfer

        # 调高求知欲与对象 a 饥渴度，使其内驱冲浪动机超过门槛 0.42
        d_np = orch.id_engine.state.drives.to_numpy()
        d_np[1] = 0.78  # eros_curiosity
        d_np[4] = 0.10  # thanatos_nirvana
        orch.id_engine.state.drives = type(orch.id_engine.state.drives).from_numpy(d_np)
        orch.objet_a.hunger = 0.85
        orch.objet_a.target_signifier = "精密机械与控制论"

        cur_i_surf = surfer.compute_surfing_motivation()
        print(f"当前自主冲浪内驱强度: I_surf = {cur_i_surf:.3f} (门槛 theta_surf = 0.42)")
        self.assertGreaterEqual(cur_i_surf, 0.42)

        # 执行自主冲浪闭环
        hunger_before = orch.objet_a.hunger
        cycle_result = surfer.run_surf_cycle(force=True, target_platform="bilibili")
        self.assertEqual(cycle_result.get("status"), "completed")
        self.assertIn("target_video", cycle_result)
        self.assertIn("ego_speech", cycle_result)
        self.assertIn("action_result", cycle_result)

        # 验证冲浪后饥渴度泄压与心智更新
        hunger_after = orch.objet_a.hunger
        self.assertLess(hunger_after, hunger_before, "冲浪完成后对象 a 饥渴度应得到一定程度满足与下降")
        print(f"[冲浪完成] 搜索词: '{cycle_result['query']}', 观看视频: '{cycle_result['target_video']}'")
        print(f"智能体评论产出: '{cycle_result['ego_speech'][:25]}...'")
        print(f"饥渴度变化: {hunger_before:.2f} -> {hunger_after:.2f}")

        print("[PASS] E4: 心跳内驱自主冲浪四阶段闭环验证通过！")

    def test_e5_social_feedback_reconsolidation_and_superego_synthesis(self):
        """【E5 验收】社交经验再巩固与超我律令顿悟内化测试"""
        print("\n" + "="*60)
        print("【E5 验收】社交经验再巩固与超我律令顿悟测试")
        print("="*60)

        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=False)

        # 先在海马体写入一条初始探索记忆
        trace = orch.vault.add_explicit_memory(
            summary="自主发表关于拉冈三界计算模型的公开长评",
            monologue="希望外部他者能理解符号界与实在界的张力",
            embedding=np.random.randn(orch.dyn_params.embedding_dim),
            affect_valence=0.1
        )
        init_valence = trace.affect_valence

        # 1. 模拟注入上行正向反馈: 获赞与正面讨论 (upvote)
        upvote_event = SocialFeedbackEvent(
            source_platform="bilibili",
            event_type="upvote",
            associated_action_id="act_test_001",
            content_digest="多位用户点赞了你的深度技术评论并表示深受启发",
            valence_delta=0.45,
            intensity=0.8,
            timestamp=time.time()
        )
        fb_res1 = orch.ingest_social_feedback(upvote_event)
        updated_trace = orch.vault.get_trace(trace.mem_id)
        self.assertGreater(updated_trace.affect_valence, init_valence, "获赞后关联记忆的效价应显著上升")
        print(f"[正向疗愈再巩固] 记忆效价: {init_valence:.2f} -> {updated_trace.affect_valence:.2f}")

        # 2. 模拟注入网络恶评与恶意网暴 (cyber_attack)
        laws_count_before = len(orch.superego.state.laws)
        attack_event = SocialFeedbackEvent(
            source_platform="bilibili",
            event_type="cyber_attack",
            associated_action_id="act_test_001",
            content_digest="遭遇无端人身攻击、恶意嘲讽与侮辱性谩骂能指",
            valence_delta=-0.80,
            intensity=0.95,
            timestamp=time.time()
        )
        fb_res2 = orch.ingest_social_feedback(attack_event)
        laws_count_after = len(orch.superego.state.laws)

        # 验证是否内化了新的超我社交防卫律令或生成潜意识创伤
        self.assertGreater(laws_count_after, laws_count_before, "遭受恶意网暴后超我应合成出针对公共社交场域的防卫性新律令")
        newest_law = orch.superego.state.laws[-1]
        print(f"[超我律令顿悟] 顿悟合成新律令: 《{newest_law.content}》 (来源: {newest_law.source}, 权威度: {newest_law.weight})")
        self.assertTrue(any(kw in newest_law.content for kw in ["攻击", "言论", "他者", "边界", "防卫", "保持", "距离", "审视", "社交", "冷眼", "公共"]))

        # 3. 验证 PsycheAgentAPI 的 v3.0 具身接口闭环 (embodied_step / get_embodied_status / set_browser_session)
        from api import PsycheAgentAPI
        agent_api = PsycheAgentAPI(state_path=TMP_TEST_STATE, auto_load=False)
        agent_api.orchestrator.llm_config.run_mode = RunMode.MOCK
        agent_api.orchestrator.browser_bridge.session_vault.session_path = TMP_TEST_SESSIONS
        session_res = agent_api.set_browser_session("bilibili", {"SESSDATA": "mock_cookie_123"})
        self.assertEqual(session_res["status"], "success")
        status_res = agent_api.get_embodied_status()
        self.assertIn("bilibili", status_res["browser_bridge"]["sessions"])
        step_res = agent_api.embodied_step(
            modality="video",
            source_platform="bilibili",
            text_content="拉康三界与机器意识",
            visual_summary="冷色调机械齿轮交错运转"
        )
        self.assertEqual(step_res["modality"], "video_stream")
        self.assertIsNotNone(step_res["action"])
        self.assertIsNotNone(step_res["action_result"])

        print("[PASS] E5: 社交反馈再巩固、创伤压抑、超我律令顿悟与 API 具身接口全部验证通过！")


def run_all_v3_tests():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestV3EmbodiedVerification)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    if not result.wasSuccessful():
        raise AssertionError("v3.0 具身验收测试未全部通过")


if __name__ == "__main__":
    unittest.main()
