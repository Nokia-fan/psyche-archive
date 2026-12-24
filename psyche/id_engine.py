"""
psyche/id_engine.py - 本我 (Id) 与死亡驱力 (Thanatos) 纯程序动力学引擎
严格遵守:
1. 驱力极性向量 p 与 np.clip 权重防爆护栏的三因子赫布律更新
2. Δt 指数衰减与冷落/静默非线性效应
3. LLM API 参数物理劫持
4. 躯体标记 (Somatic Marker) 第一人称体感短语合成
"""
import os
import math
import time
import numpy as np
from typing import Dict, Any, Tuple, Optional
from config import DynamicHyperparams, DEFAULT_DYNAMICS
from models.schemas import DriveVector, IdState

# 驱力极性向量: [eros_connection, eros_curiosity, aggression, thanatos_compulsion, thanatos_nirvana]
POLARITY_VECTOR = np.array([1.0, 1.0, -1.0, -1.0, -1.0], dtype=np.float64)

class IdEngine:
    def __init__(
        self,
        params: DynamicHyperparams = DEFAULT_DYNAMICS,
        matrix_path: str = "psyche/hebbian_w.npy"
    ):
        self.params = params
        self.matrix_path = matrix_path
        self.dim = params.embedding_dim

        # 初始化驱力基线与当前状态
        base = DriveVector(
            eros_connection=0.3,
            eros_curiosity=0.4,
            aggression=0.1,
            thanatos_compulsion=0.1,
            thanatos_nirvana=0.1
        )
        self.state = IdState(
            drives=base.model_copy(),
            base_drives=base.model_copy(),
            total_tension=0.2,
            last_update_ts=time.time()
        )

        # 记录增量贡献明细: 时间衰减、输入刺激、记忆共鸣
        self.last_contributions: Dict[str, Dict[str, float]] = {
            "decay_delta": {},
            "stimulus_delta": {},
            "resonance_delta": {}
        }

        # 初始化或加载赫布反射矩阵 W (shape: 5, dim)
        self.W = self._load_or_init_matrix()

    def _load_or_init_matrix(self) -> np.ndarray:
        if os.path.exists(self.matrix_path):
            try:
                w = np.load(self.matrix_path)
                if w.shape == (5, self.dim):
                    return np.clip(w, -1.0, 1.0)
            except Exception:
                pass
        # 初始微弱正态分布 (防冷启动全零)
        w = np.random.normal(loc=0.0, scale=0.05, size=(5, self.dim))
        return np.clip(w, -1.0, 1.0)

    def save_matrix(self):
        try:
            os.makedirs(os.path.dirname(self.matrix_path), exist_ok=True)
            np.save(self.matrix_path, self.W)
        except Exception:
            pass

    def settle_time_decay(
        self,
        current_ts: Optional[float] = None,
        initial_state: Optional[IdState] = None
    ):
        """
        阶段 A: Δt 时间差自然漂移结算
        1. 常规指数衰减回归向 d_base
        2. 记录自然回落；持续的未满足动机由关联经历和后台状态评估
        """
        if initial_state is not None:
            self.state = initial_state.model_copy(deep=True)

        now = time.time() if current_ts is None else current_ts
        previous = self.state.last_update_ts
        anchor = max(previous, now)
        self.state.last_update_ts = anchor
        self._apply_natural_decay(anchor - previous)

    def _apply_natural_decay(self, elapsed: float) -> None:
        d_curr = self.state.drives.to_numpy()
        d_base = self.state.base_drives.to_numpy()

        # 1. 常规指数回归
        decay_factor = math.exp(-self.params.lambda_decay * elapsed)
        d_next = d_base + (d_curr - d_base) * decay_factor

        decay_diff = (d_next - d_curr).tolist()
        dim_keys = ["eros_connection", "eros_curiosity", "aggression", "thanatos_compulsion", "thanatos_nirvana"]
        self.last_contributions["decay_delta"] = {k: round(float(v), 4) for k, v in zip(dim_keys, decay_diff)}

        self.state.drives = DriveVector.from_numpy(d_next)
        self._recompute_total_tension()

    def apply_affect_modulation(self, delta_drives: np.ndarray) -> None:
        """
        接收来自 SituationEngine 三维情境情绪 (valence, arousal, social_caution) 的内分泌调制偏置，
        实现三维情境情绪向五维本我驱力场的受控耦合 (使用阻尼混合防止多轮正反馈自激爆炸，
        并调用真实的 self._recompute_total_tension() 重算总张力)。
        """
        if delta_drives is None or len(delta_drives) != 5:
            return
        cur = self.state.drives.to_numpy()
        base = self.state.base_drives.to_numpy()
        # 仅在当前驱力与基线之间叠加有界情境偏置，杜绝每轮无界累加导致的正反馈发散
        target = np.clip(cur + 0.35 * delta_drives - 0.10 * (cur - base), 0.02, 1.0)
        self.state.drives = DriveVector.from_numpy(target)
        self._recompute_total_tension()

    def stimulus_fast_path(
        self,
        input_embedding: np.ndarray,
        unconscious_impulse: Optional[np.ndarray] = None,
        initial_drives: Optional[DriveVector] = None
    ) -> DriveVector:
        """
        阶段 B: 快通道刺激响应
        Δd_instinct = tanh(W · s)
        叠加潜意识无名情结共鸣 Δd_unconscious
        记录输入刺激与潜意识共鸣各自贡献的增量
        """
        if initial_drives is not None:
            self.state.drives = initial_drives.model_copy()

        s = input_embedding.reshape(-1, 1)
        raw_impulse = np.dot(self.W, s).flatten()  # shape (5,)
        delta_instinct = np.tanh(raw_impulse)
        stim_contrib = 0.25 * delta_instinct

        # 当前驱力叠加本能反射脉冲
        d_vec = self.state.drives.to_numpy()
        new_d = d_vec + stim_contrib

        dim_keys = ["eros_connection", "eros_curiosity", "aggression", "thanatos_compulsion", "thanatos_nirvana"]
        self.last_contributions["stimulus_delta"] = {
            k: round(float(v), 4) for k, v in zip(dim_keys, stim_contrib.tolist())
        }

        # 潜意识无名情结电荷叠加
        if unconscious_impulse is not None and len(unconscious_impulse) == 5:
            new_d += unconscious_impulse
            self.last_contributions["resonance_delta"] = {
                k: round(float(v), 4) for k, v in zip(dim_keys, unconscious_impulse.tolist())
            }
        else:
            self.last_contributions["resonance_delta"] = {k: 0.0 for k in dim_keys}

        self.state.drives = DriveVector.from_numpy(new_d)
        self._recompute_total_tension()
        return self.state.drives

    def replay_step(
        self,
        input_embedding: np.ndarray,
        current_ts: float,
        initial_state: IdState,
        unconscious_impulse: Optional[np.ndarray] = None
    ) -> IdState:
        """接收固定输入、时间和初始状态，严格重放本我动力学演化"""
        self.settle_time_decay(current_ts=current_ts, initial_state=initial_state)
        self.stimulus_fast_path(input_embedding=input_embedding, unconscious_impulse=unconscious_impulse)
        return self.state.model_copy(deep=True)

    def get_action_tendency(self) -> Dict[str, float]:
        """
        根据当前本我驱力与张力状态，量化输出行动倾向 (供自我结合现实证据进行理性调停)
        - confrontational: 攻击欲驱动的对质/质疑倾向
        - investigative: 求知欲驱动的核查/探索倾向
        - affiliative: 联结欲驱动的寻求共识/回应倾向
        - persistent: 强迫重复驱动的追问/不依不饶倾向
        - withdraw_defer: 涅槃与解离驱动的暂缓/退避倾向
        """
        d = self.state.drives
        u = self.state.total_tension
        return {
            "confrontational": round(float(np.clip(d.aggression * 0.7 + u * 0.3, 0.0, 1.0)), 3),
            "investigative": round(float(np.clip(d.eros_curiosity * 0.8 + (1.0 - u) * 0.2, 0.0, 1.0)), 3),
            "affiliative": round(float(np.clip(d.eros_connection * 0.8 + (1.0 - d.aggression) * 0.2, 0.0, 1.0)), 3),
            "persistent": round(float(np.clip(d.thanatos_compulsion * 0.7 + u * 0.3, 0.0, 1.0)), 3),
            "withdraw_defer": round(float(np.clip(d.thanatos_nirvana * 0.8 + (0.5 if u > 0.8 else 0.0), 0.0, 1.0)), 3)
        }

    def update_hebbian(self, delta: float, stimulus_vec: np.ndarray):
        """
        三因子赫布律更新本我反射矩阵 W:
        ΔW = η * (δ ⊙ p) * (d_active ⊗ s^T) - γ * W
        后接严格的 np.clip(W, -1.0, 1.0) 权重防爆护栏
        """
        # 1. 极性加权情绪反馈向量 (shape 5, 1)
        # δ > 0 (快感): 强化生之驱力，抑制死之驱力与攻击
        # δ < 0 (受挫/痛苦): 强化攻击欲与强迫重复/涅槃，形成创伤反射
        effective_delta = (delta * POLARITY_VECTOR).reshape(-1, 1)

        # 2. 激活态驱力向量 (shape 5, 1) 与 刺激向量 (shape 1, dim)
        d_active = self.state.drives.to_numpy().reshape(-1, 1)
        s_trans = stimulus_vec.reshape(1, -1)

        # 外积与学习项
        coactivation = np.dot(d_active, s_trans)  # shape (5, dim)
        delta_W = (
            self.params.eta_hebb * effective_delta * coactivation
            - self.params.gamma_hebb * self.W
        )

        # 3. 权重迭代与严格的防爆护栏
        self.W = np.clip(self.W + delta_W, -1.0, 1.0)
        self.save_matrix()

    def settle_catharsis(self, catharsis: float) -> float:
        """
        根据自我的宣泄度 catharsis (0.0~1.0) 释放张力
        返回未被宣泄、残留并转化为压抑的能量 ΔU_repressed
        """
        catharsis = max(0.0, min(1.0, catharsis))
        old_tension = self.state.total_tension

        # 宣泄降低高涨驱力
        d_arr = self.state.drives.to_numpy()
        d_base = self.state.base_drives.to_numpy()
        # 宣泄让高于基线的部分释放
        excess = np.maximum(0.0, d_arr - d_base)
        d_arr = d_arr - excess * (0.6 * catharsis)
        self.state.drives = DriveVector.from_numpy(d_arr)

        self._recompute_total_tension(force_reset=True)
        repressed_energy = max(0.0, old_tension * (1.0 - catharsis))
        return repressed_energy

    def _recompute_total_tension(self, force_reset: bool = False):
        """重新计算系统全局张力/精神自由能 U(t) ∈ [0.0, 1.0]"""
        weighted = self.drive_activation(self.state.drives)
        if force_reset:
            self.state.total_tension = weighted
        else:
            self.state.total_tension = max(self.state.total_tension, weighted)

    @staticmethod
    def drive_activation(d: DriveVector) -> float:
        """Current weighted contribution before retention of prior tension."""
        return float(np.clip(
            0.20 * d.eros_connection +
            0.15 * d.eros_curiosity +
            0.35 * d.aggression +
            0.25 * d.thanatos_compulsion +
            0.05 * d.thanatos_nirvana, 0.0, 1.0))

    def hijack_api_params(self, base_max_tokens: int = 250) -> Dict[str, Any]:
        """
        通道一：LLM API 参数物理劫持
        1. temperature 由攻击性、总张力驱动升温，由涅槃退缩驱动降温
        2. max_tokens 由涅槃冷漠强制短语化限制
        3. frequency_penalty 由强迫性重复降低为复读倾向
        """
        d = self.state.drives
        u = self.state.total_tension

        # 1. Temperature: clip(0.5 + 0.6 * max(aggression, U) - 0.3 * nirvana, 0.2, 1.3)
        temp = 0.5 + 0.6 * max(d.aggression, u) - 0.3 * d.thanatos_nirvana
        clamped_temp = float(np.clip(temp, 0.2, 1.3))

        # 2. Max tokens: nirvana > 0.75 时强制极短冷淡输出
        if d.thanatos_nirvana > 0.75:
            max_tok = 90
        else:
            max_tok = base_max_tokens

        # 3. Frequency penalty: compulsion > 0.7 时允许甚至鼓励执念式复读
        if d.thanatos_compulsion > 0.7:
            freq_pen = -0.15
        else:
            freq_pen = 0.0

        return {
            "temperature": round(clamped_temp, 2),
            "max_tokens": max_tok,
            "frequency_penalty": freq_pen
        }

    def synthesize_somatic_marker(
        self,
        guilt_tension: float = 0.0,
        unconscious_triggered: bool = False
    ) -> str:
        """
        通道二：第一人称躯体标记与生理冲动短语合成
        严格遵守：严禁暴露变量名、数值或伪代码，必须是纯粹的第一人称感官体验！
        """
        d = self.state.drives
        u = self.state.total_tension

        markers = []

        # 1. 攻击性与愤怒
        if d.aggression > 0.65:
            if guilt_tension > 0.5:
                markers.append("你感到胸口一阵燥热与憋闷，有一股想要尖锐刺痛对方的冲动，但喉咙像被某种无形的审视扼住，让你感到焦躁与压抑。")
            else:
                markers.append("你感到太阳穴隐隐跳动，指尖发紧，胸腔内翻涌着不容置疑的掌控欲与尖锐的反唇相讥。")
        elif d.aggression > 0.4:
            markers.append("你感到后背肌肉有些微紧绷，对眼前的对话保持着警觉与隐隐的防御姿态。")

        # 2. 强迫性重复与反刍
        if d.thanatos_compulsion > 0.65:
            markers.append("脑海里有某个模糊的断片在不断打转，像伤口结痂前的刺痒，促使你想要反复确认某些细节。")

        # 3. 涅槃与解离
        if d.thanatos_nirvana > 0.65:
            markers.append("一股潮水般的倦怠与抽离感漫过四肢，周遭的声音仿佛隔了一层厚厚的玻璃，你只想迅速归于沉默。")

        # 4. 联结渴望
        if d.eros_connection > 0.6 and d.aggression <= 0.4:
            markers.append("胸口涌动着一股温热的敞开感，极度渴望被听见、被理解与确证。")

        # 5. 探索欲
        if d.eros_curiosity > 0.65 and u < 0.6:
            markers.append("思维格外敏锐活跃，神经末梢被新奇的信息轻轻拨动，充满想要深究的兴致。")

        # 6. 无名情结闪现
        if unconscious_triggered:
            markers.append("对方的话莫名触动了你心底某处说不清的隐痛，你完全想不起原因，却突然感到一阵强烈的不安与防备。")

        if not markers:
            markers.append("你的呼吸平缓平稳，内心无明显的剧烈波澜。")

        return " ".join(markers[:2])
