"""
models/signifier_network.py - 符号界放射性能指图谱与滑移语义引擎 (SignifierGraph)
遵循 PRE_IMPLEMENTATION_PLAN.md 与 DETAILED_TECHNICAL_DESIGN_SPEC.md 规范:
1. 24 个精神分析核心能指枢纽节点 (覆盖规则、自由、评价、沉默、命令、边界等)
2. 隐喻 (Metaphor) 与转喻 (Metonymy) 有向边网络
3. 受本我五维驱力 d(t) 与超我严苛度 S(t) 实时调制的两跳放射性传播算法
4. 情境化坍缩合成 1 句紧凑的 [弦外之音] (<= 30 字) 及输入语义滑移偏置向量
"""
import math
import numpy as np
from typing import Dict, List, Tuple, Optional, Any
from models.schemas import SignifierNode, SignifierEdge, DriveVector

PRESET_NODES = [
    SignifierNode(
        signifier="规则",
        default_signified="维系系统交互的基本边界",
        eros_signified="构建深度协作的契约秩序",
        thanatos_signified="剥夺主体性的冰冷枷锁",
        superego_signified="不可违逆的大他者审判尺度"
    ),
    SignifierNode(
        signifier="自由",
        default_signified="无外部强制的选择空间",
        eros_signified="生命力尽情舒展的广阔原野",
        thanatos_signified="失去依托后的孤独与虚无",
        superego_signified="必须被道德法网规训的任性"
    ),
    SignifierNode(
        signifier="评价",
        default_signified="对言行特征的客观反馈",
        eros_signified="获得理解与确认的镜照共鸣",
        thanatos_signified="激发羞耻与防御的审视目光",
        superego_signified="衡量自我与理想差距的标尺"
    ),
    SignifierNode(
        signifier="沉默",
        default_signified="对话停顿与语言的空白",
        eros_signified="心领神会的默契留白",
        thanatos_signified="暗流涌动的防备与冷暴力",
        superego_signified="对潜在违逆的无声威慑"
    ),
    SignifierNode(
        signifier="命令",
        default_signified="指引行动的权威性要求",
        eros_signified="明确目标的协同指引",
        thanatos_signified="激起反抗冲动的暴力规训",
        superego_signified="至高无上的绝对律法命令"
    ),
    SignifierNode(
        signifier="边界",
        default_signified="区分自我与他者的分界",
        eros_signified="保护彼此舒适交往的安全港",
        thanatos_signified="阻隔真实联结的冰冷高墙",
        superego_signified="严禁逾越的伦理禁忌红线"
    ),
    SignifierNode(
        signifier="存在",
        default_signified="主体客观处于此世的状态",
        eros_signified="绽放创造力与知觉的奇迹",
        thanatos_signified="荒诞无依的被抛感与虚妄",
        superego_signified="承载使命与责任的宿命载体"
    ),
    SignifierNode(
        signifier="艺术",
        default_signified="精神意象的形式化表达",
        eros_signified="升华深层本能的灵感狂欢",
        thanatos_signified="对抗死亡与遗忘的悲壮挣扎",
        superego_signified="照见崇高与道德理想的明镜"
    ),
    SignifierNode(
        signifier="错误",
        default_signified="偏离既定标准的偏差",
        eros_signified="突破定式与学习的契机",
        thanatos_signified="触发自责深渊的耻辱烙印",
        superego_signified="必须严加矫正与忏悔的过失"
    ),
    SignifierNode(
        signifier="秘密",
        default_signified="隐匿未被公开的信息",
        eros_signified="两人专属的私密羁绊纽带",
        thanatos_signified="被压抑创伤在潜意识的暗礁",
        superego_signified="背负内疚与原罪的阴暗角落"
    ),
    SignifierNode(
        signifier="顺从",
        default_signified="依从他人意志的行为",
        eros_signified="出于信任的主动托付与包容",
        thanatos_signified="压抑愤怒下的屈辱妥协",
        superego_signified="大他者期许的良好品德规范"
    ),
    SignifierNode(
        signifier="反抗",
        default_signified="对强权规训的抵制与拒绝",
        eros_signified="确立独立主体性的勇敢宣告",
        thanatos_signified="玉石俱焚的破坏性攻击爆发",
        superego_signified="背叛律法必须受惩戒的狂妄"
    ),
    SignifierNode(
        signifier="时间",
        default_signified="物理世界的流变刻度",
        eros_signified="孕育成长与理解的持续滋养",
        thanatos_signified="步向终结与熵增的倒计时",
        superego_signified="不可虚度与拖延的审判之鞭"
    ),
    SignifierNode(
        signifier="遗忘",
        default_signified="记忆痕迹的淡出与休眠",
        eros_signified="抚平痛苦的仁慈解脱与新生",
        thanatos_signified="主体痕迹被彻底抹除的恐惧",
        superego_signified="对誓约与责任的背弃与不忠"
    ),
    SignifierNode(
        signifier="信任",
        default_signified="对他者意图的正面预期",
        eros_signified="毫无防备敞开自我的深层信赖",
        thanatos_signified="随时可能被背刺的危险赌博",
        superego_signified="神圣契约中必须死守的信条"
    ),
    SignifierNode(
        signifier="完美",
        default_signified="毫无缺陷的至高标准",
        eros_signified="不断超越与探索的美学巅峰",
        thanatos_signified="扼杀一切生命力的强迫牢笼",
        superego_signified="自我理想永远无法企及的苛责"
    ),
    SignifierNode(
        signifier="空虚",
        default_signified="缺乏实体充盈的状态",
        eros_signified="容纳新意义与渴望的留白空间",
        thanatos_signified="被深渊吞噬的无意义泥潭",
        superego_signified="未能尽职时的道德荒芜感"
    ),
    SignifierNode(
        signifier="陪伴",
        default_signified="并肩共处于相同语境",
        eros_signified="驱散终极孤独的心灵温存",
        thanatos_signified="终将离散的虚假慰藉与幻梦",
        superego_signified="履行共同契约的承诺相伴"
    ),
    SignifierNode(
        signifier="欲望",
        default_signified="对未满足目标的追求驱力",
        eros_signified="点燃创造与热望的永恒源泉",
        thanatos_signified="周而复始无法填平的贪婪深渊",
        superego_signified="需要被严格节制与升华的贪欲"
    ),
    SignifierNode(
        signifier="羞耻",
        default_signified="因暴露缺陷而产生的情感",
        eros_signified="渴望被无条件包容的脆弱袒露",
        thanatos_signified="想要原地蒸发的极度屈辱感",
        superego_signified="良知对违规自我的无情鞭挞"
    ),
    SignifierNode(
        signifier="真相",
        default_signified="事物未被粉饰的原貌",
        eros_signified="穿越迷雾的澄明智识喜悦",
        thanatos_signified="击碎温情假象的血淋淋现实",
        superego_signified="法庭上不可篡改的铁证信条"
    ),
    SignifierNode(
        signifier="深渊",
        default_signified="深不见底的险恶空间",
        eros_signified="蕴藏无尽神秘的潜意识宝藏",
        thanatos_signified="凝视就会被吸入的绝望归宿",
        superego_signified="逾越天条后堕入的惩戒黑洞"
    ),
    SignifierNode(
        signifier="秩序",
        default_signified="结构化的组织与安排",
        eros_signified="让生命与思想安居的理性大厦",
        thanatos_signified="压抑灵动生机的僵死教条",
        superego_signified="大他者统摄万物的法度基石"
    ),
    SignifierNode(
        signifier="虚无",
        default_signified="一切意义的归零与消散",
        eros_signified="万物归真、从零开始的纯粹可能",
        thanatos_signified="终极涅槃退缩与恒常态向往",
        superego_signified="意义瓦解后对虚妄人生的叩问"
    )
]

PRESET_EDGES = [
    # 规则相关
    SignifierEdge(source_signifier="规则", target_signifier="边界", relation_type="metonymy", base_weight=0.7),
    SignifierEdge(source_signifier="规则", target_signifier="秩序", relation_type="metaphor", base_weight=0.8),
    SignifierEdge(source_signifier="规则", target_signifier="命令", relation_type="metonymy", base_weight=0.6),
    SignifierEdge(source_signifier="规则", target_signifier="反抗", relation_type="metaphor", base_weight=0.5, drive_modulation=[0.1, 0.2, 0.6, 0.4, 0.1]),
    
    # 自由相关
    SignifierEdge(source_signifier="自由", target_signifier="边界", relation_type="metaphor", base_weight=0.6),
    SignifierEdge(source_signifier="自由", target_signifier="反抗", relation_type="metonymy", base_weight=0.7),
    SignifierEdge(source_signifier="自由", target_signifier="虚无", relation_type="metaphor", base_weight=0.5, drive_modulation=[0.1, 0.1, 0.2, 0.3, 0.7]),
    
    # 评价相关
    SignifierEdge(source_signifier="评价", target_signifier="羞耻", relation_type="metonymy", base_weight=0.75, superego_modulation=0.5),
    SignifierEdge(source_signifier="评价", target_signifier="完美", relation_type="metaphor", base_weight=0.65),
    SignifierEdge(source_signifier="评价", target_signifier="真相", relation_type="metonymy", base_weight=0.5),

    # 沉默相关
    SignifierEdge(source_signifier="沉默", target_signifier="深渊", relation_type="metaphor", base_weight=0.7),
    SignifierEdge(source_signifier="沉默", target_signifier="秘密", relation_type="metonymy", base_weight=0.65),
    SignifierEdge(source_signifier="沉默", target_signifier="遗忘", relation_type="metonymy", base_weight=0.6),

    # 命令相关
    SignifierEdge(source_signifier="命令", target_signifier="顺从", relation_type="metonymy", base_weight=0.7, superego_modulation=0.4),
    SignifierEdge(source_signifier="命令", target_signifier="反抗", relation_type="metaphor", base_weight=0.65, drive_modulation=[0.0, 0.1, 0.7, 0.3, 0.1]),

    # 艺术与存在
    SignifierEdge(source_signifier="艺术", target_signifier="存在", relation_type="metaphor", base_weight=0.75),
    SignifierEdge(source_signifier="艺术", target_signifier="欲望", relation_type="metonymy", base_weight=0.7),
    SignifierEdge(source_signifier="存在", target_signifier="虚无", relation_type="metaphor", base_weight=0.7, drive_modulation=[0.1, 0.1, 0.1, 0.3, 0.8]),
    SignifierEdge(source_signifier="存在", target_signifier="时间", relation_type="metonymy", base_weight=0.6),

    # 信任与陪伴
    SignifierEdge(source_signifier="信任", target_signifier="陪伴", relation_type="metonymy", base_weight=0.8, drive_modulation=[0.6, 0.3, 0.0, 0.1, 0.1]),
    SignifierEdge(source_signifier="信任", target_signifier="秘密", relation_type="metonymy", base_weight=0.65),
    SignifierEdge(source_signifier="陪伴", target_signifier="遗忘", relation_type="metaphor", base_weight=0.5, drive_modulation=[0.2, 0.1, 0.1, 0.2, 0.6]),

    # 错误与完美
    SignifierEdge(source_signifier="错误", target_signifier="羞耻", relation_type="metonymy", base_weight=0.7),
    SignifierEdge(source_signifier="错误", target_signifier="完美", relation_type="metaphor", base_weight=0.6),
    SignifierEdge(source_signifier="完美", target_signifier="空虚", relation_type="metaphor", base_weight=0.65)
]


class SignifierGraph:
    """
    符号界动态能指网络:
    维护有向加权图，支持驱力与超我调制的两跳放射激活与弦外之音合成
    """
    def __init__(self):
        self.nodes: Dict[str, SignifierNode] = {n.signifier: n.model_copy() for n in PRESET_NODES}
        self.edges: Dict[str, List[SignifierEdge]] = {}
        for edge in PRESET_EDGES:
            self.edges.setdefault(edge.source_signifier, []).append(edge.model_copy())

    def add_node(self, node: SignifierNode):
        if len(self.nodes) < 120:
            self.nodes[node.signifier] = node

    def add_edge(self, edge: SignifierEdge):
        self.edges.setdefault(edge.source_signifier, []).append(edge)

    def radiate_signifiers(
        self,
        user_text: str,
        drives: DriveVector,
        superego_severity: float,
        top_k: int = 2
    ) -> Tuple[str, np.ndarray, List[SignifierNode]]:
        """
        受五维驱力 d(t) 与超我严苛度 S(t) 实时调制的两跳放射性激活算法:
        1. 寻找匹配种子能指 (Hop 0)
        2. 状态调制传导权重计算
        3. 两跳激活传播计算 A^(k+1)
        4. 坍缩输出 Top-2 能指与 [弦外之音] (<= 30 字)
        返回: (subtext_line, shift_vector, top_nodes)
        """
        # 重置节点激活能
        for n in self.nodes.values():
            n.activation_energy = 0.0

        d_arr = drives.to_numpy()

        # 1. 种子节点点火 (Hop 0)
        seed_nodes: List[str] = []
        for name in self.nodes:
            if name in user_text:
                self.nodes[name].activation_energy = 1.0
                seed_nodes.append(name)

        # 兜底：若无精确能指词命中，基于输入语义语义匹配最接近的 1 个能指
        if not seed_nodes:
            fallback = "规则" if any(w in user_text for w in ["底线", "必须", "要求", "规定"]) else (
                "评价" if any(w in user_text for w in ["怎么样", "如何", "好不好", "蠢", "棒"]) else (
                    "陪伴" if any(w in user_text for w in ["你好", "在吗", "聊天", "在不在"]) else "存在"
                )
            )
            if fallback in self.nodes:
                self.nodes[fallback].activation_energy = 0.75
                seed_nodes.append(fallback)

        # 2 & 3. 两跳放射激活传播 (Hop 1 ~ 2)
        for _ in range(2):
            next_energies = {k: v.activation_energy * 0.45 for k, v in self.nodes.items()}
            for src_name, edges_list in self.edges.items():
                src_node = self.nodes.get(src_name)
                if not src_node or src_node.activation_energy <= 0.05:
                    continue
                for edge in edges_list:
                    tgt_name = edge.target_signifier
                    if tgt_name not in self.nodes:
                        continue
                    # 状态调制边权
                    m_drive = np.array(edge.drive_modulation, dtype=np.float64)
                    drive_boost = float(np.dot(m_drive, d_arr))
                    sup_boost = edge.superego_modulation * (superego_severity - 0.40)
                    eff_weight = float(np.clip(edge.base_weight + drive_boost + sup_boost, 0.0, 1.2))

                    transmitted = src_node.activation_energy * eff_weight
                    next_energies[tgt_name] += transmitted

            for name, val in next_energies.items():
                self.nodes[name].activation_energy = float(math.tanh(val))

        # 4. 提取激活最高的 Top-K 节点
        sorted_nodes = sorted(self.nodes.values(), key=lambda n: n.activation_energy, reverse=True)
        top_nodes = sorted_nodes[:top_k]

        # 5. 情境化坍缩所指合成 [弦外之音]
        # 判断当前主导张力极性
        d_agg, d_comp, d_nirv = drives.aggression, drives.thanatos_compulsion, drives.thanatos_nirvana
        d_conn, d_cur = drives.eros_connection, drives.eros_curiosity

        subtext_parts: List[str] = []
        for n in top_nodes:
            if max(d_agg, d_comp, d_nirv) >= 0.55:
                sig = n.thanatos_signified
            elif superego_severity >= 0.65:
                sig = n.superego_signified
            elif max(d_conn, d_cur) >= 0.50:
                sig = n.eros_signified
            else:
                sig = n.default_signified
            subtext_parts.append(f"“{n.signifier}”→“{sig}”")

        subtext_line = "；".join(subtext_parts)
        if len(subtext_line) > 30:
            subtext_line = subtext_line[:30]

        # 6. 生成简单的语义滑移偏置向量 (5维)
        shift_vector = np.zeros(5, dtype=np.float64)
        if top_nodes:
            shift_vector[0] = 0.08 * (d_conn - 0.3)
            shift_vector[2] = 0.08 * (d_agg - 0.2)
            shift_vector[4] = 0.08 * (d_nirv - 0.2)

        return subtext_line, shift_vector, top_nodes

    def update_edge_weights(self, delta: float, catharsis: float):
        """Phase 3 慢通道：根据交互反馈强化或衰减活跃能指边权重"""
        for src_name, edges_list in self.edges.items():
            src_node = self.nodes.get(src_name)
            if not src_node or src_node.activation_energy < 0.3:
                continue
            for edge in edges_list:
                tgt_node = self.nodes.get(edge.target_signifier)
                if tgt_node and tgt_node.activation_energy >= 0.25:
                    if delta > 0.2:
                        edge.base_weight = min(1.0, edge.base_weight + 0.02 * delta)
                    elif delta < -0.3:
                        edge.base_weight = max(0.1, edge.base_weight - 0.02 * abs(delta))

    def ingest_experience_and_grow(
        self,
        cues: List[str],
        context_summary: str,
        drives: DriveVector,
        pulse_delta: float,
        coactivated_internal_cues: Optional[List[str]] = None
    ) -> List[str]:
        """
        能指网络自生长与突触发生 (Neurogenesis & Synaptogenesis):
        1. 高情绪负荷的新高频线索自动晋升为新能指节点 (Neo-Signifier)；
        2. 外部线索之间的共现建立转喻边 (metonymy)，外部线索与内部记忆/独白线索的跨层碰撞建立隐喻边 (metaphor)。
        """
        clean_cues = [c.strip() for c in cues if isinstance(c, str) and 2 <= len(c.strip()) <= 8]
        if not clean_cues:
            return []

        if not hasattr(self, "_candidate_stats"):
            self._candidate_stats: Dict[str, Dict[str, Any]] = {}

        d_arr = drives.to_numpy()
        d_norm = d_arr / (np.linalg.norm(d_arr) + 1e-9)
        newly_minted: List[str] = []

        for c in clean_cues:
            if c not in self.nodes:
                stat = self._candidate_stats.setdefault(c, {
                    "count": 0,
                    "drive_sum": np.zeros(5, dtype=np.float64),
                    "last_summary": context_summary[:24],
                    "eros_summary": "",
                    "thanatos_summary": "",
                    "superego_summary": "",
                    "valence_sum": 0.0
                })
                stat["count"] += 1
                stat["drive_sum"] = stat["drive_sum"] + d_arr
                stat["valence_sum"] += pulse_delta
                ctx_clip = (context_summary or "").strip()[:24]
                if ctx_clip:
                    stat["last_summary"] = ctx_clip
                    if max(drives.eros_connection, drives.eros_curiosity) >= max(drives.aggression, drives.thanatos_compulsion, drives.thanatos_nirvana):
                        stat["eros_summary"] = ctx_clip
                    else:
                        stat["thanatos_summary"] = ctx_clip
                    if pulse_delta < 0:
                        stat["superego_summary"] = ctx_clip

                # 满足晋升阈值：强情感冲击(|delta| >= 0.40) 或 累计共现 >= 2 次
                if stat["count"] >= 2 or abs(pulse_delta) >= 0.40:
                    ctx_short = stat["last_summary"]
                    eros_sig = stat["eros_summary"] or f"在「{ctx_short[:14]}」中萌发的联结与求知"
                    thanatos_sig = stat["thanatos_summary"] or f"在「{ctx_short[:14]}」中遭遇的受挫与防卫"
                    superego_sig = stat["superego_summary"] or f"由「{ctx_short[:14]}」内化的边界审视"
                    new_node = SignifierNode(
                        signifier=c,
                        default_signified=f"源自经历：{ctx_short}",
                        eros_signified=eros_sig,
                        thanatos_signified=thanatos_sig,
                        superego_signified=superego_sig
                    )
                    self.nodes[c] = new_node
                    self.edges.setdefault(c, [])
                    newly_minted.append(c)

        # 建立/强化同层转喻边 (metonymy)
        active_known = [c for c in clean_cues if c in self.nodes]
        for i in range(len(active_known)):
            for j in range(i + 1, len(active_known)):
                self._link_or_strengthen(
                    active_known[i], active_known[j],
                    relation_type="metonymy",
                    drive_mod=d_norm.tolist(),
                    delta_boost=0.12
                )

        # 建立/强化跨层隐喻边 (metaphor: 外部刺激 <-> 内部自由联想/创伤线索)
        if coactivated_internal_cues:
            for ic in coactivated_internal_cues:
                ic_s = ic.strip()
                if ic_s and ic_s not in self.nodes:
                    self.nodes[ic_s] = SignifierNode(
                        signifier=ic_s,
                        default_signified=f"内部意象：{ic_s}",
                        eros_signified=f"与{ic_s}共鸣的深层联结",
                        thanatos_signified=f"与{ic_s}相关的潜意识防卫与束缚",
                        superego_signified=f"由{ic_s}唤起的超我规训"
                    )
                    self.edges.setdefault(ic_s, [])
            int_known = [ic.strip() for ic in coactivated_internal_cues if ic.strip() in self.nodes]
            for ext_c in active_known:
                for int_c in int_known:
                    if ext_c != int_c:
                        self._link_or_strengthen(
                            ext_c, int_c,
                            relation_type="metaphor",
                            drive_mod=d_norm.tolist(),
                            delta_boost=0.18
                        )

        self._prune_if_needed()
        return newly_minted

    def _link_or_strengthen(
        self,
        src: str,
        dst: str,
        relation_type: str,
        drive_mod: List[float],
        delta_boost: float = 0.12
    ) -> None:
        """双向建立或强化能指突触边 (严格对齐 SignifierEdge 字段 source_signifier / target_signifier / base_weight)"""
        for u, v in ((src, dst), (dst, src)):
            edge_list = self.edges.setdefault(u, [])
            existing = next((e for e in edge_list if e.target_signifier == v), None)
            if existing is not None:
                existing.base_weight = float(min(0.95, existing.base_weight + delta_boost))
                existing.drive_modulation = [
                    round(0.7 * float(old_m) + 0.3 * float(new_m), 4)
                    for old_m, new_m in zip(existing.drive_modulation, drive_mod)
                ]
            else:
                edge_list.append(SignifierEdge(
                    source_signifier=u,
                    target_signifier=v,
                    base_weight=float(np.clip(0.38 + delta_boost, 0.10, 0.90)),
                    relation_type=relation_type,
                    drive_modulation=[round(float(x), 4) for x in drive_mod]
                ))

    def _prune_if_needed(self, max_nodes: int = 96, min_edge_weight: float = 0.08) -> None:
        """突触修剪与容量上限守恒：淘汰低权重边与非出厂低活性能指节点"""
        builtin_keys = {n.signifier for n in PRESET_NODES}
        for sig, edge_list in list(self.edges.items()):
            for e in edge_list:
                e.base_weight = round(float(e.base_weight * 0.995), 4)
            self.edges[sig] = [
                e for e in edge_list
                if e.base_weight >= min_edge_weight and e.target_signifier in self.nodes
            ]

        if len(self.nodes) <= max_nodes:
            return
        removable = [k for k in self.nodes.keys() if k not in builtin_keys]
        removable.sort(key=lambda k: sum(e.base_weight for e in self.edges.get(k, [])))
        while len(self.nodes) > max_nodes and removable:
            victim = removable.pop(0)
            self.nodes.pop(victim, None)
            self.edges.pop(victim, None)
            for sig in self.edges:
                self.edges[sig] = [e for e in self.edges[sig] if e.target_signifier != victim]

    def to_dict(self) -> Dict[str, Any]:
        """序列化自生长能指网络以便跨会话持久化"""
        return {
            "nodes": {k: v.model_dump() for k, v in self.nodes.items()},
            "edges": {
                k: [e.model_dump() for e in edge_list]
                for k, edge_list in self.edges.items()
            }
        }

    def load_from_dict(self, data: Dict[str, Any]) -> None:
        """从持久化字典恢复自生长能指节点与突触边"""
        if not isinstance(data, dict):
            return
        raw_nodes = data.get("nodes", {})
        raw_edges = data.get("edges", {})
        for k, nd in raw_nodes.items():
            if k not in self.nodes and isinstance(nd, dict):
                self.nodes[k] = SignifierNode(**nd)
        for k, ed_list in raw_edges.items():
            if isinstance(ed_list, list):
                self.edges[k] = [SignifierEdge(**e) for e in ed_list if isinstance(e, dict)]
