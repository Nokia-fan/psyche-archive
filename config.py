"""
config.py - 精神分析认知智能体全局配置与超参数
"""
import os
from enum import Enum
from typing import List
from dataclasses import dataclass, field

class RunMode(str, Enum):
    MOCK = "mock"       # 零 API Key 本地仿真模式
    OPENAI = "openai"   # OpenAI / 兼容协议 (vLLM, Ollama, DeepSeek, 智谱等)
    GEMINI = "gemini"   # Google Gemini 原生 API
    DISABLED = "disabled" # 禁用模式 (工单 2): 零远程模型调用，纯确定性符号推演
    SCRIPT = "script"   # 脚本模式 (工单 2): 预设候选提案与注入回放

@dataclass
class DynamicHyperparams:
    # --- 动力学超参数 ---
    lambda_decay: float = 0.005      # 本我向基线指数回归衰减率 (秒级或轮次级)
    eta_hebb: float = 0.08           # 赫布律学习率 η
    gamma_hebb: float = 0.02         # 赫布矩阵权重衰减率 γ
    alpha_superego: float = 0.30     # 被压抑能量向超我严苛度的寄生转化率 α
    beta_superego_decay: float = 0.02# 超我严苛度每轮自然平复衰减率
    theta_unconscious: float = 0.65  # 潜意识无名情结共鸣余弦相似度阈值
    theta_dream: float = 1.0         # 触发休眠期梦境重组的累积潜意识电荷阈值
    sleep_threshold_sec: float = 300 # 判定进入休眠期的时间间隔阈值 (秒)
    batch_settle_rounds: int = 8     # 慢通道二级批处理触发周期 N

    # --- v2.0 动力学与心跳超参数 ---
    theta_activation: float = 0.70       # 双轨联想唤醒阈值 θ_act
    theta_jouissance: float = 0.92       # 实在界享乐过载熔断阈值 θ_jouissance
    theta_loop_index: float = 0.82       # 受虐/狂热死循环指数熔断阈值 θ_loop
    heartbeat_interval_sec: float = 60.0 # 后台自主心跳巡检周期 (秒)
    enable_proactive_message: bool = False # 是否允许心跳主动发信

    # --- v3.0 具身感官与执行器超参数 ---
    theta_surf: float = 0.42             # 内源冲浪冲动唤醒阈值 θ_surf
    action_rate_limit_per_min: int = 5   # 单分钟最大外拓写操作频率限制
    browser_driver_mode: str = "mock_sandbox" # 浏览器驱动模式: mock_sandbox / playwright / cdp_openclaw

    # 向量维度
    embedding_dim: int = 128

    # --- P1 任务循环资源预算 ---
    max_task_tool_calls: int = 5
    max_task_tokens: int = 16000
    max_task_duration_sec: float = 150.0
    foreground_action_budget_sec: float = 90.0
    final_response_budget_sec: float = 30.0
    final_response_reserved_tokens: int = 512
    background_daily_token_limit: int = 12000
    background_hourly_call_limit: int = 6
    # 原生内核中的滚动冷却只限制后台模型请求。
    enable_token_idle: bool = False
    token_idle_window_sec: float = 600.0
    token_idle_threshold: int = 300000
    token_idle_duration_sec: float = 600.0
    enable_python_sandbox: bool = False
    max_generation_rounds: int = 6
    autonomous_candidate_daily_limit: int = 3
    autonomous_candidate_max_active: int = 3
    autonomous_candidate_max_tokens: int = 12000
    autonomous_candidate_max_tool_calls: int = 4
    autonomous_candidate_max_duration_sec: float = 600.0
    http_proxy_url: str = ''

    # --- 工单 1: 后台沉思工作器超参数 ---
    enable_deliberation_worker: bool = True
    enable_continuous_cognition: bool = False
    enable_local_cognitive_kernel: bool = False
    enable_web_grounded_reasoning: bool = False
    enable_kernel_web_discovery: bool = True
    deliberation_worker_poll_interval_sec: float = 0.5
    deliberation_worker_lease_sec: float = 120.0

    # --- 脱机 Level 3+ 亚符号自主与统计归纳超参数 ---
    enable_offline_statistical_induction: bool = False
    enable_offline_subsymbolic_deliberation: bool = False

    # --- 2026-11-09 持续执行与调用/发呆规范超参数 ---
    build_id: str = "psyche-2026.11.09-continuous-r1"
    slice_max_duration_sec: float = 30.0
    slice_max_tool_calls: int = 3
    task_max_active_duration_sec: float = 600.0
    task_max_total_tool_calls: int = 30
    command_default_timeout_sec: float = 15.0
    scheduled_rest_intervals: List[str] = field(default_factory=lambda: ["23:30-07:00"])
    preference_half_life_days: float = 30.0
    preference_entry_score: float = 0.45
    preference_entry_confidence: float = 0.60
    preference_exit_score: float = 0.30

    # --- 2026-11-10 自主思考与发呆规范超参数 ---
    min_rest_duration_sec: float = 60.0
    max_rest_duration_sec: float = 86400.0

@dataclass
class LLMConfig:
    run_mode: RunMode = RunMode.MOCK
    remote_calls_enabled: bool = True  # User-controlled paid-call pause; retain model, memory and work.
    
    # OpenAI 兼容配置
    openai_api_key: str = field(default_factory=lambda: os.environ.get("OPENAI_API_KEY", ""))
    openai_base_url: str = field(default_factory=lambda: os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    ego_model: str = field(default_factory=lambda: os.environ.get("EGO_MODEL", "gpt-4o-mini"))
    meta_model: str = field(default_factory=lambda: os.environ.get("META_MODEL", "gpt-4o-mini"))
    request_timeout_sec: float = 12.0
    
    # Gemini 配置
    gemini_api_key: str = field(default_factory=lambda: os.environ.get("GEMINI_API_KEY", ""))
    gemini_base_url: str = field(default_factory=lambda: os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com"))
    gemini_model: str = field(default_factory=lambda: os.environ.get("GEMINI_MODEL", "gemini-1.5-flash"))
    
    # Token 预算与安全截断
    ego_max_tokens: int = 250
    meta_max_tokens: int = 120
    dynamic_context_max_tokens: int = 350
    monologue_min_chars: int = 40

    # 生成超参与思考模式
    temperature: float = 0.7
    top_p: float = 0.95
    enable_thinking: bool = False
    thinking_budget: int = 1024

    # P0: 模型窗口、输入预算与历史管理配置
    model_context_window: int = 8192
    max_input_budget_chars: int = 3500
    max_history_budget_chars: int = 1200
    max_current_task_chars: int = 1800
    monologue_max_chars: int = 70

@dataclass
class VoiceConfig:
    # 语音输入 (STT) 槽位
    stt_provider: str = "web_speech"  # web_speech, whisper, sherpa_onnx, funasr
    stt_api_url: str = ""
    stt_api_key: str = ""
    stt_model: str = "whisper-1"
    stt_language: str = "zh"
    stt_auto_send: bool = True

    # 语音输出 (TTS) 槽位
    tts_provider: str = "web_speech"  # web_speech, edge_tts, openai_tts, cosyvoice
    tts_api_url: str = ""
    tts_api_key: str = ""
    tts_voice: str = "zh-CN-XiaoxiaoNeural"
    tts_speed: float = 1.0
    tts_pitch: float = 1.0
    tts_auto_play: bool = False

# 默认全局配置实例
DEFAULT_DYNAMICS = DynamicHyperparams()
DEFAULT_LLM = LLMConfig()
DEFAULT_VOICE = VoiceConfig()
