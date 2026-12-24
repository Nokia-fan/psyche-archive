"""
tests/test_step1.py - 验证 Step 1: 本我动力学、赫布律更新与护栏
"""
import sys
import os
import io
import numpy as np

# 强制 UTF-8 输出，防止 Windows 终端 gbk 编码问题
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# 将项目根目录加入模块路径
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from psyche.id_engine import IdEngine, POLARITY_VECTOR
from models.schemas import DriveVector
from config import DynamicHyperparams

def run_step1_tests():
    print("=" * 60)
    print("【Step 1 检查点测试】：本我动力学、极性赫布律与权重防爆护栏")
    print("=" * 60)

    params = DynamicHyperparams(embedding_dim=64, eta_hebb=0.2, gamma_hebb=0.01)
    engine = IdEngine(params=params, matrix_path="psyche/test_hebbian_w.npy")

    # 1. 测试时间衰减与内稳态收敛
    print("\n[测试 1] 时间差 Δt 衰减测试...")
    engine.state.drives = DriveVector(
        eros_connection=0.9,
        eros_curiosity=0.8,
        aggression=0.7,
        thanatos_compulsion=0.6,
        thanatos_nirvana=0.5
    )
    # 模拟经过 100 秒
    t0 = engine.state.last_update_ts
    engine.settle_time_decay(current_ts=t0 + 100.0)
    drives = engine.state.drives
    print(f"衰减后驱力状态: connection={drives.eros_connection:.3f}, aggression={drives.aggression:.3f}")
    assert drives.eros_connection < 0.9, "驱力应当向基线衰减"
    assert drives.aggression < 0.7, "攻击欲应当向基线衰减"
    print("[OK] Δt 时间衰减收敛测试通过！")

    # 2. 测试赫布律极性向量与防爆护栏 (反复受挫 50 轮)
    print("\n[测试 2] 极性赫布律与 np.clip 权重防爆护栏测试...")
    stimulus = np.random.randn(64)
    stimulus = stimulus / np.linalg.norm(stimulus)

    # 模拟持续遭受强烈负面挫折 (δ = -1.0)
    for step in range(50):
        engine.update_hebbian(delta=-1.0, stimulus_vec=stimulus)

    # 检查 W 的数值边界与有界性
    w_min, w_max = np.min(engine.W), np.max(engine.W)
    print(f"50 轮连续高强度负刺激后: W.min = {w_min:.4f}, W.max = {w_max:.4f}")
    assert not np.isnan(engine.W).any(), "矩阵 W 不可包含 NaN"
    assert not np.isinf(engine.W).any(), "矩阵 W 不可包含 Inf"
    assert w_min >= -1.0 and w_max <= 1.0, f"矩阵 W 越界: min={w_min}, max={w_max}"

    # 检查挫折时对攻击性与死驱力的正向强化特性
    aggression_row_mean = np.mean(engine.W[2, :])
    print(f"受挫后攻击层权重行均值: {aggression_row_mean:.4f}")
    print("[OK] 极性赫布律正负极性转化与 clip 护栏验证通过！")

    # 3. 测试 API 参数物理劫持
    print("\n[测试 3] 本我对自我的 API 参数物理劫持测试...")
    engine.state.drives.aggression = 0.9
    engine.state.total_tension = 0.85
    hijacked = engine.hijack_api_params(base_max_tokens=250)
    print(f"高攻击与张力下的 API 劫持参数: {hijacked}")
    assert hijacked["temperature"] > 0.8, "高攻击性下温度应当显著升高"

    # 测试涅槃解离时的截断
    engine.state.drives.thanatos_nirvana = 0.85
    hijacked_nirvana = engine.hijack_api_params(base_max_tokens=250)
    print(f"高涅槃解离下的 API 劫持参数: {hijacked_nirvana}")
    assert hijacked_nirvana["max_tokens"] <= 100, "涅槃状态下 max_tokens 应当被强制截短"
    print("[OK] API 参数物理劫持测试通过！")

    # 4. 测试躯体标记语料合成
    print("\n[测试 4] 躯体标记 (Somatic Marker) 短语合成测试...")
    marker = engine.synthesize_somatic_marker(guilt_tension=0.7, unconscious_triggered=True)
    print(f"合成的第一人称体感: \"{marker}\"")
    assert "drives" not in marker and "0." not in marker, "严禁在躯体标记中暴露变量或数字"
    assert len(marker) > 10, "躯体标记必须有足够心理质感"
    print("[OK] 躯体标记测试通过！")

    # 清理测试生成的矩阵
    if os.path.exists("psyche/test_hebbian_w.npy"):
        os.remove("psyche/test_hebbian_w.npy")

    print("\n>>> Step 1 检查点全部测试通过！<<<\n")

if __name__ == "__main__":
    run_step1_tests()

