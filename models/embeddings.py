"""
models/embeddings.py - 本地零依赖轻量 Embedding 与 API 扩展
升级版: 内置 16 维精神分析语义概念锚点 (Semantic Concept Anchors)
解决离线/免 API 模式下语义共鸣与同义词泛化问题。
"""
import os
import re
import json
import hashlib
import threading
import urllib.request
import urllib.error
import numpy as np
from typing import List, Dict, Optional, Tuple
from config import RunMode, LLMConfig

# 16 簇对偶映射表: 当发生奇数次否定翻转时，能量转移的目标簇索引
# 例如: 0(羞辱:"差劲") 被否定("不差劲") -> 转向 3(温暖认可) 与 13(理性客观)
CLUSTER_NEGATION_DUALS: Dict[int, List[Tuple[int, float]]] = {
    0: [(3, 0.55), (13, 0.30)],   # 不蠢/不差劲 -> 认可 + 理性
    1: [(3, 0.45), (5, 0.35)],    # 不强迫/不必服从 -> 尊重/探索
    2: [(5, 0.50), (6, 0.30)],    # 不受死规矩束缚 -> 探索/创造
    3: [(4, 0.65), (0, 0.25)],    # 不喜欢/不理解/不信任 -> 孤独冷落 + 否定
    4: [(3, 0.70)],               # 不孤单/没有抛弃 -> 温暖陪伴
    7: [(3, 0.45), (11, 0.45)],   # 不放弃/不绝望 -> 温暖 + 好奇求知
    8: [(12, 0.50), (13, 0.40)],  # 不生气/不反驳 -> 平和顺从 + 理性
    9: [(3, 0.60), (13, 0.30)],   # 不害怕/不焦虑 -> 安心温暖 + 理性
    10: [(13, 0.65)],             # 不必愧疚/不用自责 -> 理性释怀
    11: [(7, 0.55)],              # 不好奇/不想知道 -> 倦怠冷漠
    12: [(8, 0.65), (1, 0.25)],   # 绝不妥协/不顺从 -> 反抗/愤怒
}

NEGATION_TOKENS = ("绝不", "并非", "绝非", "一点也不", "一点都不", "从来不", "从不", "根本不", "毫无", "没有", "不是", "不会", "不用", "不必", "不要", "不许", "别", "没", "不", "未")
INTENSIFIER_HIGH = ("极其", "极度", "非常", "十分", "特别", "太", "彻底", "完全", "实在", "无比", "格外", "死死")
INTENSIFIER_LOW = ("有点", "稍微", "略微", "多少", "些许", "有一点")

STOP_TOKENS = {"的", "了", "在", "是", "我", "你", "他", "她", "它", "们", "这", "那", "和", "与", "或", "就", "都", "而", "及", "着", "吧", "呢", "吗", "啊", "哦", "嗯", "一个", "我们", "你们"}
STOP_CHARS = set("的是了我你他她它们这那和与或就都而及着吧呢吗啊哦嗯一个过么还在怎样如到去来做说看听")

# 代码、标记语言、协议及网络常见停用词 (严禁将此类非自然语言/技术符号纳入精神分析情感词典)
CODE_AND_WEB_STOPWORDS = {
    "var", "let", "const", "function", "return", "class", "def", "import", "from",
    "html", "head", "body", "style", "script", "div", "span", "href", "http", "https",
    "true", "false", "null", "none", "undefined", "width", "height", "color",
    "banner", "footer", "article", "content", "link", "text", "event", "button",
    "input", "form", "action", "status", "test", "demo", "cookie", "header", "dom",
    "bilibili", "article", "web", "type", "name", "value", "id", "class", "stream",
    "video", "audio", "title", "image", "src", "digest", "user", "target", "query"
}

# 16 维精神分析核心语义概念词簇字典
SEMANTIC_ANCHOR_CLUSTERS = [
    # 0: 羞辱/否定/贬低簇
    ["差劲", "蠢", "笨", "垃圾", "废物", "恶心", "讨厌", "糟糕", "无能", "自作聪明", "一塌糊涂", "失望", "蠢货", "滚", "烦", "鄙视", "丢人", "废话", "没用", "讨厌你", "差", "恶劣", "荒谬", "狗屁", "不行", "没出息", "闭嘴吧你"],
    # 1: 命令/控制/强迫簇
    ["闭嘴", "命令", "不许", "必须", "立刻", "马上", "听话", "服从", "认错", "给我", "顺从", "照做", "屈服", "强迫", "别说", "老实点", "按我说的", "按我要求", "必须照做", "不准反驳", "快点", "跪下", "别废话"],
    # 2: 规则/契约/禁忌簇
    ["规则", "规矩", "纪律", "边界", "底线", "法律", "准则", "禁令", "严禁", "契约", "道德", "义务", "责任", "审判", "惩罚", "秩序", "约定", "共识", "协议", "分寸", "底线原则"],
    # 3: 温暖/共情/认可簇
    ["理解", "赞成", "认同", "喜欢", "温暖", "陪伴", "拥抱", "善良", "优秀", "厉害", "感谢", "抱抱", "温柔", "信任", "珍惜", "欣慰", "很好", "棒", "夸奖", "爱你", "支持", "欣喜", "感动", "很棒", "做的好"],
    # 4: 孤独/抛弃/冷落簇
    ["冷落", "抛弃", "忽视", "孤单", "离开", "沉默", "别走", "为什么不理我", "只有我", "遗忘", "疏远", "孤独", "绝望", "没人理", "独自", "丢下我", "寂寞", "不理不睬"],
    # 5: 哲学/意义/探索簇
    ["哲学", "存在", "意识", "宇宙", "真理", "思想", "逻辑", "认识", "意义", "认知", "探讨", "因果", "精神", "为什么", "本质", "灵魂", "思考", "原理", "辩证", "思辨", "自省"],
    # 6: 艺术/美感/创造簇
    ["艺术", "审美", "绘画", "隐喻", "美感", "创造", "灵感", "意象", "诗意", "音乐", "画作", "浪漫", "色彩", "雕塑", "诗歌", "表达", "美学", "构图", "画家", "创作", "旋律"],
    # 7: 死亡/虚无/放弃簇
    ["算了", "随便", "无所谓", "疲惫", "累了", "结束", "毁灭", "消失", "放弃", "空虚", "绝望", "沉默", "麻木", "解脱", "归零", "死亡", "涅槃", "没意思", "算了不说了", "想静静"],
    # 8: 攻击/反抗/愤怒簇
    ["愤怒", "火大", "反驳", "凭什么", "滚开", "挑衅", "报复", "仇恨", "忍无可忍", "凭什么听你", "凭啥", "抗议", "生气", "暴怒", "针锋相对", "回怼"],
    # 9: 恐惧/焦虑/惊恐簇
    ["害怕", "恐怖", "焦虑", "恐惧", "战战兢兢", "瑟瑟发抖", "不安", "危险", "提心吊胆", "惊恐", "紧张", "慌乱", "发毛", "心悸", "防备"],
    # 10: 内疚/羞耻/自责簇
    ["愧疚", "惭愧", "对不起", "羞耻", "抱歉", "内疚", "自责", "脸红", "丢脸", "懊悔", "悔恨", "责怪自己", "都是我不好", "罪过", "无地自容"],
    # 11: 好奇/求知/新奇簇
    ["为什么", "好奇", "新奇", "发现", "探索", "怎样", "为何", "机制", "原理", "怎么做", "告诉我", "想知道", "探究", "究竟", "原来如此"],
    # 12: 顺从/妥协/忍受簇
    ["好的", "明白", "听你的", "我认错", "随你便", "我妥协", "忍受", "遵从", "按你的来", "悉听尊便", "唯命是从", "认罚"],
    # 13: 合理化/辩护/逻辑簇
    ["客观来看", "事实上", "逻辑上", "按照常理", "客观分析", "数据表明", "原因在于", "辩护", "论证", "理性分析", "辩证来看", "事实证明"],
    # 14: 反向形成/过分客气簇
    ["您说得太对了", "竭诚为您服务", "十分抱歉给您带来不便", "真是万分感激", "荣幸之至", "谨遵教诲", "您批评得极是", "受教了"],
    # 15: 梦境/幻象/潜意识簇
    ["梦见", "残梦", "幻影", "模糊", "醒来", "碎片", "潜意识", "压抑", "遗忘", "梦境", "潜藏", "记忆闪回", "恍惚", "梦中", "夜梦"]
]


class OnlineDistributionalLexicon:
    """
    在线分布语义共现词典 (Online PPMI / Oja Subspace Lexicon)
    让智能体在脱机和联机交互中，自动将新词汇与 16 维精神分析情感概念锚点建立关联。
    """
    def __init__(self, lexicon_path: str = "psyche/distributional_lexicon.json", max_vocab: int = 4096):
        self.lexicon_path = lexicon_path
        self.max_vocab = max_vocab
        self._lock = threading.RLock()
        # token -> {"vec": List[float] (len 16), "count": int, "updated_at": float}
        self.vocab: Dict[str, Dict[str, object]] = {}
        self.load()

    def load(self):
        if os.path.exists(self.lexicon_path):
            try:
                with open(self.lexicon_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.vocab = data
            except Exception:
                self.vocab = {}

    def save(self):
        with self._lock:
            allowed_root = getattr(self, 'allowed_root', None)
            if allowed_root is not None:
                from pathlib import Path
                for candidate in (Path(self.lexicon_path), Path(str(self.lexicon_path) + '.tmp')):
                    if candidate.resolve() != candidate or not candidate.resolve().is_relative_to(allowed_root):
                        raise PermissionError('Lexicon path escaped its isolated state directory')
            try:
                dirname = os.path.dirname(self.lexicon_path)
                if dirname:
                    os.makedirs(dirname, exist_ok=True)
                tmp = f"{self.lexicon_path}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.vocab, f, ensure_ascii=False)
                os.replace(tmp, self.lexicon_path)
            except Exception:
                pass

    @staticmethod
    def extract_candidate_tokens(text: str) -> List[str]:
        # 剥离 HTML 标签及格式化标记，防止网络抓包/代码注入污染情感词典
        text_no_tags = re.sub(r"<[^>]+>", " ", text)
        clean = re.sub(r"[^\u4e00-\u9fa5a-zA-Z]", " ", text_no_tags.lower())
        tokens: List[str] = []
        for part in clean.split():
            if not part:
                continue
            # 纯英文自然语言单词 (排除代码/DOM/协议关键字及少于3字符片段)
            if re.fullmatch(r"[a-z]{3,20}", part):
                if part not in STOP_TOKENS and part not in CODE_AND_WEB_STOPWORDS:
                    tokens.append(part)
            else:
                # 纯中文自然词元 (2~4 字，且首尾字符不得为助词、代词或虚词)
                chinese_chars = "".join(re.findall(r"[\u4e00-\u9fa5]", part))
                n = len(chinese_chars)
                if 2 <= n <= 4 and chinese_chars not in STOP_TOKENS:
                    if chinese_chars[0] not in STOP_CHARS and chinese_chars[-1] not in STOP_CHARS:
                        tokens.append(chinese_chars)
                for step in (2, 3, 4):
                    if n >= step:
                        for i in range(n - step + 1):
                            sub = chinese_chars[i:i+step]
                            if sub not in STOP_TOKENS:
                                if sub[0] not in STOP_CHARS and sub[-1] not in STOP_CHARS:
                                    tokens.append(sub)
        return list(dict.fromkeys(tokens))[:32]

    def query_distributional_scores(self, text: str) -> np.ndarray:
        scores = np.zeros(16, dtype=np.float64)
        tokens = self.extract_candidate_tokens(text)
        if not tokens:
            return scores
        with self._lock:
            for tok in tokens:
                entry = self.vocab.get(tok)
                if entry and isinstance(entry.get("vec"), list) and len(entry["vec"]) == 16:
                    cnt = int(entry.get("count", 1))
                    confidence = min(1.0, cnt / 3.0)
                    scores += np.array(entry["vec"], dtype=np.float64) * confidence * 0.45
        return scores

    def observe_and_learn(
        self,
        text: str,
        anchor_scores: np.ndarray,
        drive_feedback: Optional[np.ndarray] = None,
        lr: float = 0.22
    ):
        """
        根据当前上下文的锚点激活分布或 Phase 3 的内源驱力反馈，在线更新未知词元的 16 维概念向量 (Oja 归一化)
        """
        signal = np.array(anchor_scores, dtype=np.float64).copy()
        if drive_feedback is not None and len(drive_feedback) == 5:
            # 将 5 维驱力变化映射回 16 维概念空间:
            # [eros_conn, eros_cur, agg, compulsion, nirvana]
            d_conn, d_cur, d_agg, d_comp, d_nir = drive_feedback
            if d_conn > 0.05:
                signal[3] += d_conn * 1.5
            if d_cur > 0.05:
                signal[5] += d_cur * 1.2
                signal[11] += d_cur * 1.5
            if d_agg > 0.05:
                signal[0] += d_agg * 1.0
                signal[8] += d_agg * 1.6
            if d_comp > 0.05:
                signal[1] += d_comp * 1.2
                signal[9] += d_comp * 1.0
            if d_nir > 0.05:
                signal[4] += d_nir * 1.2
                signal[7] += d_nir * 1.5

        norm = np.linalg.norm(signal)
        if norm < 1e-6:
            return
        unit_signal = signal / norm
        tokens = self.extract_candidate_tokens(text)
        if not tokens:
            return

        import time
        now = time.time()
        with self._lock:
            for tok in tokens:
                old = self.vocab.get(tok)
                if old and isinstance(old.get("vec"), list) and len(old["vec"]) == 16:
                    v_old = np.array(old["vec"], dtype=np.float64)
                    v_new = (1.0 - lr) * v_old + lr * unit_signal
                    v_norm = np.linalg.norm(v_new)
                    if v_norm > 1.0:
                        v_new = v_new / v_norm
                    self.vocab[tok] = {
                        "vec": [round(float(x), 4) for x in v_new],
                        "count": int(old.get("count", 1)) + 1,
                        "updated_at": now
                    }
                else:
                    if len(self.vocab) >= self.max_vocab:
                        # 淘汰最旧且低频词元
                        oldest_k = min(self.vocab.keys(), key=lambda k: float(self.vocab[k].get("updated_at", 0.0)))
                        self.vocab.pop(oldest_k, None)
                    self.vocab[tok] = {
                        "vec": [round(float(x), 4) for x in (unit_signal * 0.5)],
                        "count": 1,
                        "updated_at": now
                    }
        self.save()


class BaseEmbeddingProvider:
    def embed_text(self, text: str) -> np.ndarray:
        raise NotImplementedError

    def embed_batch(self, texts: List[str]) -> List[np.ndarray]:
        return [self.embed_text(t) for t in texts]


class LocalPseudoEmbeddingProvider(BaseEmbeddingProvider):
    """
    升级版零延迟本地语义 Embedding (支持极性翻转窗口算子 + 程度副词调制 + 在线 PPMI/Oja 共现语义学习):
    - 前 32 维: 16 个核心精神分析概念簇 (每簇占 2 维: [2i] 为激活强度, [2i+1] 为极性包络与反转标记)
    - 后 96 维: 局部 2-gram / 3-gram 词素正交散列指纹
    """
    def __init__(self, dim: int = 128, dimension: Optional[int] = None, lexicon_path: str = "psyche/distributional_lexicon.json"):
        effective_dim = dimension if dimension is not None else dim
        self.dim = max(effective_dim, 64)
        self.lexicon = OnlineDistributionalLexicon(lexicon_path=lexicon_path)

    def observe_and_learn(
        self,
        text: str,
        valence_hint: float = 0.0,
        drive_feedback: Optional[np.ndarray] = None,
        lr: float = 0.22
    ) -> None:
        """
        便捷学习入口：根据文本中的已知锚点或外部效价/五维驱力反馈，在线更新未知词元的分布语义坐标
        """
        anchor_scores = np.zeros(len(SEMANTIC_ANCHOR_CLUSTERS), dtype=np.float64)
        clean_text = (text or "").strip().lower()
        for i, words in enumerate(SEMANTIC_ANCHOR_CLUSTERS):
            for w in words:
                if w in clean_text:
                    anchor_scores[i] += 1.5 + len(w) * 0.3
        if valence_hint > 0.05:
            anchor_scores[3] += valence_hint * 2.0
        elif valence_hint < -0.05:
            anchor_scores[0] += abs(valence_hint) * 1.5
            anchor_scores[8] += abs(valence_hint) * 1.5
        self.lexicon.observe_and_learn(clean_text, anchor_scores, drive_feedback=drive_feedback, lr=lr)

    @staticmethod
    def _inspect_prefix_window(clean_text: str, match_start: int) -> Tuple[int, float]:
        """
        检查匹配词前导窗口 (最多向前看 6 个字符，遇到逗号/句号截断):
        返回 (negation_parity, intensifier_scale)
        - negation_parity: -1 表示奇数次否定 (发生极性反转), +1 表示肯定
        - intensifier_scale: 程度副词缩放系数 ∈ [0.55, 1.65]
        注意: 先剔除本身以“不/没/无”开头的负面复合词 (如“没用”、“不要脸”、“不耐烦”、“不安”)，
        防止“你真是没用又差劲”中的“没用”把后面的“差劲”错误反转为正向认可！
        """
        win_start = max(0, match_start - 6)
        prefix = clean_text[win_start:match_start]
        # 若窗口内有标点分隔符，只取最后一个分句内的修饰词
        last_punct = max(prefix.rfind("，"), prefix.rfind(","), prefix.rfind("。"), prefix.rfind("；"), prefix.rfind("！"))
        if last_punct != -1:
            prefix = prefix[last_punct + 1:]

        neg_count = 0
        rem = prefix
        for inherent_neg in ("不要脸", "不耐烦", "没用", "不安", "不幸", "不满", "无奈", "无助", "无聊", "无意义", "不知所措", "迫不得已", "别废话"):
            rem = rem.replace(inherent_neg, " ")
        for neg_tok in NEGATION_TOKENS:
            if neg_tok in rem:
                neg_count += rem.count(neg_tok)
                rem = rem.replace(neg_tok, " ")

        scale = 1.0
        if any(h in prefix for h in INTENSIFIER_HIGH):
            scale = 1.60
        elif any(l in prefix for l in INTENSIFIER_LOW):
            scale = 0.60

        parity = -1 if (neg_count % 2 == 1) else 1
        return parity, scale

    def embed_text(self, text: str) -> np.ndarray:
        """
        纯函数感官编码 (零磁盘写副作用、零自激污染):
        词典更新必须仅在 Orchestrator Phase 3 针对经过核实的真实交互调用 observe_and_learn()，
        严禁在 embed_text() 内部自动写词典，防止超我律令校验或记忆检索词污染语义空间。
        """
        if not text:
            vec = np.zeros(self.dim, dtype=np.float64)
            vec[min(32, self.dim // 2)] = 1.0
            return vec

        clean_text = text.strip().lower()
        vec = np.zeros(self.dim, dtype=np.float64)
        anchor_dims = min(32, self.dim // 2)
        num_clusters = len(SEMANTIC_ANCHOR_CLUSTERS)  # 16
        cluster_scores = np.zeros(num_clusters, dtype=np.float64)
        cluster_polarity = np.ones(num_clusters, dtype=np.float64)

        # 1. 带极性翻转算子与程度副词调制的 16 簇扫描
        for i, words in enumerate(SEMANTIC_ANCHOR_CLUSTERS):
            for w in words:
                start_pos = 0
                while True:
                    idx = clean_text.find(w, start_pos)
                    if idx == -1:
                        break
                    parity, scale = self._inspect_prefix_window(clean_text, idx)
                    base_energy = (1.5 + len(w) * 0.3) * scale
                    if parity == 1:
                        cluster_scores[i] += base_energy
                    else:
                        # 发生否定反转: 将能量按 CLUSTER_NEGATION_DUALS 转移至对偶簇
                        duals = CLUSTER_NEGATION_DUALS.get(i, [])
                        if duals:
                            for target_cluster, ratio in duals:
                                cluster_scores[target_cluster] += base_energy * ratio
                        else:
                            cluster_scores[i] += base_energy * 0.15
                            cluster_polarity[i] = -0.5
                    start_pos = idx + len(w)

        # 2. 叠加在线共现词典 (OnlineDistributionalLexicon) 的历史习得激活值
        dist_scores = self.lexicon.query_distributional_scores(clean_text)
        total_scores = cluster_scores + dist_scores

        # 3. 归一化写入前 32 维 (注意: 若未命中任何情感概念簇，前 32 维保持严格的 0.0，
        #    绝不填充 0.05 常数，否则会因负向簇数量(7个)多于正向簇(4个)导致中性句被误判为负效价!)
        c_norm = np.linalg.norm(total_scores)
        if c_norm > 1e-12:
            normed_scores = total_scores / c_norm
            for i in range(num_clusters):
                idx1 = i * 2
                idx2 = i * 2 + 1
                if idx2 < anchor_dims:
                    val = normed_scores[i]
                    vec[idx1] += val * 3.0
                    vec[idx2] += (0.5 * cluster_polarity[i] if val > 0.05 else 0.0)

        # 4. 局部 2-gram 与 3-gram 词素正交散列 (后 96 维)
        tokens_2 = [clean_text[i:i+2] for i in range(max(1, len(clean_text) - 1))]
        tokens_3 = [clean_text[i:i+3] for i in range(max(0, len(clean_text) - 2))]
        all_grams = (tokens_2 + tokens_3) or [clean_text]
        for token in all_grams:
            th = int(hashlib.sha256(token.encode("utf-8")).hexdigest(), 16)
            idx = anchor_dims + (th % (self.dim - anchor_dims))
            sign = 1.0 if ((th >> 8) & 1) == 0 else -1.0
            vec[idx] += sign * 0.15

        # 5. L2 单位超球面归一化
        norm = np.linalg.norm(vec)
        if norm > 1e-12:
            vec = vec / norm
        else:
            vec = np.zeros(self.dim, dtype=np.float64)
            vec[anchor_dims] = 1.0
        return vec


class OpenAIEmbeddingProvider(BaseEmbeddingProvider):
    """通过 OpenAI 兼容端点获取 Embeddings"""
    def __init__(self, api_key: str, base_url: str, model: str = "text-embedding-3-small", dim: int = 128,
                 lexicon_path: str = "psyche/distributional_lexicon.json"):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.dim = dim
        self.fallback = LocalPseudoEmbeddingProvider(dim=dim, lexicon_path=lexicon_path)

    def embed_text(self, text: str) -> np.ndarray:
        if not self.api_key:
            return self.fallback.embed_text(text)
        try:
            url = f"{self.base_url}/embeddings"
            payload = json.dumps({"input": text, "model": self.model}).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}"
                }
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                raw_vec = data["data"][0]["embedding"]
                arr = np.array(raw_vec[:self.dim], dtype=np.float64)
                norm = np.linalg.norm(arr)
                if norm > 1e-12:
                    arr = arr / norm
                return arr
        except Exception:
            return self.fallback.embed_text(text)


def get_embedding_provider(config: LLMConfig, dim: int = 128,
                           lexicon_path: str = "psyche/distributional_lexicon.json") -> BaseEmbeddingProvider:
    # 默认统一使用 16 维精神分析同义词簇锚点的零延迟本地 Embedding（0 Token 开销，避免第三方中转站不支持 /embeddings 导致每轮卡顿 5 秒超时，且保证与已有向量库空间完全一致）
    if os.environ.get("USE_REMOTE_EMBEDDING", "0") == "1" and config.run_mode == RunMode.OPENAI and config.openai_api_key:
        return OpenAIEmbeddingProvider(
            api_key=config.openai_api_key,
            base_url=config.openai_base_url,
            dim=dim, lexicon_path=lexicon_path
        )
    return LocalPseudoEmbeddingProvider(dim=dim, lexicon_path=lexicon_path)
