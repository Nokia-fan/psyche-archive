"""Offline learning for two independent article-genre questions."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite, log, sqrt
import re
import sqlite3

from .article_reference import Reference, contextual_references
from .article_objects import ArticleConceptCatalog, FACET_CONCEPT_IDS, article_scope, project_references


FACETS = ("fairy_tale", "popular_science")
LITERAL_CONTEXT = "literal_genre"

# Material / abstract subjects combined with predicates that normally require a
# living agent. Sentence boundaries matter so, for example, a person walking
# after mentioning a door and changing clauses does not count as an acting door.
_OBJECT = (r"影子|倒影|星光|月亮|星星|黎明|晨光|光阴|时间|梦|风儿|四季|春天|秋天|冬天|雨滴|海浪|"
           r"[甲乙红白]?叶子|石头|石桥|地板|[窗院房城]?门|钥匙|针线|绒线|丝线|[小短细彩毛红蓝白黑]?线|"
           r"纽扣|围巾|斗篷|[雨纸]?伞|布料|面包|肥皂|木梭|蜡笔|镜子|镜匣|篮子|灯火|果核|种子|"
           r"钟表|钟摆|纸船|风筝|提灯|灯笼|鞋袜|袜子|靴子|衣服|(?:房|车|桌|床|墙)子|井|梳子|斗笠|"
           r"绳子|匣子|围裙|袖扣|纽扣|梯子|书梯|灯芯|山脊|山峰|山岭|岛屿|石狮|雕像|候车亭|耳朵|牙齿|火焰|露珠|"
           r"[玻璃陶瓷纸木铜茶酒水]?杯[盖碟架壁口]?[子]?|盘子|碟子|汤匙|筷子|壶[盖嘴]?|瓢|桶|锅|"
           r"瓶[盖塞]?|盒[盖子]?|碗[沿盖]?|托盘|筐|钱币|硬币|票根|卡片|信封|纸片|桌面|桌脚|椅背|衣架|衣柜|帽架|书架|货架|"
           r"招牌|邮票|邮筒|信箱|收音机|录音机|账簿|桌灯|抽屉|灯罩|帽子|鞋带|路标|钟针|雨靴")
_AGENCY = (r"开口|喊道|说道|有点儿?饿|饿着|说话|讲话|唱歌|打招呼|道谢|哭|喊|唱|忘(?:却|掉|了|记)|想起(?:来)?|"
           r"做梦|睡着|起身|学会|织梦|造梦|生气|请|领来|商量|帮忙|牵着|爬出来|跑起来|亲吻|拥抱|认领|赶路|"
           r"报站|祝|要求|换衣服|逃出去|参加|辞职|承包|答应|排成队|开了?店|开了一家|走去|走进|走来|听完|听懂|失踪|"
           r"找朋友|发脾气|接到.{0,6}投诉|哭了|发誓|打官司|走过|谈论|等待|伤心|害怕|脸红|缩成|"
           r"想[给在听说去学做要和约玩见离]|说[，：自己道要想]|听见|邀|记住|认出|套上[衣裤鞋]|给[^，。；！？]{1,7}唱|"
           r"趴[到在]|弯下身|跳舞|跳上[桌床凳椅台]|长出[^，。；！？]{0,5}(?:条腿|只脚|手臂)|道(?:晚安|早安|歉)")

_ANIMAL = r"兔|虎|狐狸|松鼠|鲤鱼|鱼|鲸|鼹鼠|乌龟|海龟|鼬|蜗牛|麻雀|灰雀|蛤蟆|海星|甲虫|山羊|老山羊|黑狗|山鸡|猫|犬|白鹅|小鹿|山雀|公鸡|野鸭|蝴蝶|蜜蜂|水牛|老熊|刺猬|蜥蜴|蝙蝠|鹤|鸽"
_ROLE = r"王国|国王|法官|信使|邮差|司机|学徒|队长|士兵|公主|商人|骑士|裁缝|大夫|老板|船长|老师|同学|邻居|先生|婆婆|爷爷|奶奶|姑娘|官|员"
_MATERIAL_ENTITY = rf"(?:{_OBJECT})|[纸铜铁布木陶糖玻璃][鱼鸟鹤雀鸽燕熊人兔龙]|(?:{_ANIMAL})"

# These are observations about how the prose is written. Neither a single
# observation nor any group is an answer. Lessons determine signed weights.
_OBSERVATIONS = {
    "story_opening": r"从前|很久以前|古时候|有一回|有一[天晚夜日]|那[天晚夜](?:清晨|晚上|夜里)?",
    "story_sequence": r"起初|忽然|突然|接着|后来|终于|第二[天年日]|从此|此后|刚一|转眼|临走前|走着走着|一路上",
    "story_goal": r"决心|只好|不得不|赶忙|连忙|想了想|想办法|打算|答应|商量|请求|没想到|舍不得|帮忙|央求|好让",
    "story_resolution": r"这才|终于|从此|此后|直到|趁着|想了半天|替[^，。；]{1,5}(?:写|找|修|救|送)|直到[^，。；]{2,12}才",
    "emotion": r"高兴|开心|难过|着急|委屈|害怕|发愁|生气|抱歉|孤独|惊讶|笑了|哭了|叹了口气",
    "direct_speech": r"(?:说|问|喊|答|叫|嘀咕|低语|嚷|劝|告诉)[^。！？\n]{0,5}[：:]?\s*[“‘「\"]|[“‘「\"][^”’」\"\n]{2,50}[？！!?][”’」\"]",
    "animated_nonhuman": (
        r"(?:小[\u4e00-\u9fff]{1,2}|兔子|老鼠|青蛙|蟋蟀|狐狸|刺猬|松鼠|动物|木偶|月亮|星星|太阳|石头|路灯|"
        r"风儿|森林|影子|花朵|大树|种子|一朵云|雨滴|海浪)(?:们|先生|姑娘|太太)?[^。！？；，、：\n]{0,7}"
        r"(?:说道|对.{1,5}说|商量|小声说|开口|回答|吩咐|念叨|生气|想了想|决定|答应|劝|抱怨|唱歌|打招呼|道谢|问道)"
    ),
    "impossible_premise": (
        r"施了.{0,5}咒|魔法|仙女|精灵|巨人|许.{0,4}愿|咒语|王子|公主|妖精|[小鼠花树伞]妖|魔女|国王|纸人|[龙妖鬼怪]王|[花鼠狐龙猴树石种子山羊]精|"
        r"变成了?(?:一[颗个只座片条团]?[\u4e00-\u9fff]{1,5}|人|鸟|石头|星星)|会(?:说话|讲话|飞的车)|开口说话|飞上(?:月亮|云端)|"
        r"把.{1,6}(?:阳光|月光|夜色|星光|风|月亮)(?:装进|捧在|剪下|种在|缝在|藏进)"
    ),
    "inanimate_agency": rf"(?:{_OBJECT})(?:们|自己|自行|也|便|就|正|在|总|会|又|还|从[^，。；！？]{{1,7}}|都|管|把自己|要|能|每天|每晚|第一次|一心|突然){{0,4}}(?:{_AGENCY})",
    "unusual_ability": rf"会(?:{_AGENCY}|[走跑飞摇唱攀蹦跳][^，。；！？]{{0,3}})的(?:{_OBJECT})|(?:{_OBJECT})[^，。；！？]{{0,5}}(?:每天长|长出|领了假|已罢工|罢工|成精)",
    "fantastical_role": rf"(?:{_MATERIAL_ENTITY})(?:{_ROLE}|解释[，：]|给[^，。；！？]{{0,6}}买|抱着[^，。；！？]{{0,8}}借|雇|守城|开店)",
    "animal_human_practice": rf"(?:{_ANIMAL})[^，。；！？]{{0,4}}(?:给[^，。；！？]{{1,8}}[借买写送缝修办]|穿[^，。；！？]{{0,3}}[衣袜帽靴衫裤]|借|买[到过了]|[寄写送]信|系着领带|付钱|上学|驾[车船])",
    "impossible_setting": rf"(?:住|居|留|躲|寄住|钻进|走进|藏在|开店)[^，。；！？]{{0,7}}(?:在风里|风里|露珠里|月亮上|星星上|光阴里|影子里|倒影里|梦的[^，。；！？]{{1,4}})|(?:通往|开往|走到)[^，。；！？]{{0,8}}(?:光阴|时间走过|几年前|星期[八九]|第八天)|(?:口袋|袖子|抽屉|书页)[^，。；！？]{{0,7}}(?:通往|有条通向|伸出[^，。；！？]{{1,3}}台阶)",
    "concretized_abstract": r"(?:借|还|藏|装|分|投|剪|织|种|裹|捧|走|偷)[^。！？；，、]{0,9}(?:一片阴影|梦境|心愿|星光|时光|一刻钟|冬天|春天|黎明|月光|满天星)|(?:黎明|影子|月光|时光|一刻钟)[^。！？；，、]{0,6}(?:瓶|篮|袋|口袋|围巾|桶|装|分装)",
    "child_directed_rhythm": r"悄悄|轻轻|慢慢|蹦蹦跳跳|摇摇摆摆|\b(?:咚咚|叮咚)\b|小小的|一闪一闪|眨眨眼|拍了拍|笑嘻嘻",
    "life_episode": r"那年|小时候|放学|下班|单位|同事|母亲|父亲|妈妈|爸爸|爷爷|奶奶|家里|回家|院子|街上",
    "realistic_relationship": r"[兄姐姐哥哥弟妹]{2}|同学|老师|邻居|外公|外婆|爷爷|奶奶|母亲|爸爸|房主|同事|师傅|住户|工人",
    "human_social_acts": r"(?:同行|并肩|赶来取|来领|来接|来买|去取|去送|帮着|往前等|牵着手|赶上我|跟上他|跟上她|陪同|陪着|(?:递|抄|交)给了?[我他她]|让我递|请我递|派人|嘱咐|同席|搭把手)",
    "domestic_material_action": r"(?:拿起|端着|夹到|尝了|夹了|盛了|叠齐|叠整齐|熨好|洗好|切得|挽着|拎着|搁在|装好|戴上|系上|挂回|按下|开灯|熄灯|[装换用][新旧]?电池|摁下|取货|换鞋|收摊|数了一下)|(?:饭菜|饭碗|菜篮|柜台|摊位|市场|供销社|食堂|漆皮|漆面|货柜|围裙|车票|鞋底|尺子|玻璃珠|玻璃门|录音带|放映厅|录像带)",
    "human_remembrance": r"(?:想不起|想不到|想起|记得|还记得|回想|回忆)[^。！？；，]{1,15}|(?:那|当|去|前|今|第[一二三四五六七八九]个)年|[数几十两一二三四五六七八九]年前|[数几十两一二三四五六七八九]年后|当时|从前的我|小时候的我|如今",
    "documented_activity": r"维护单|采购单|报表|会议|查验|核对|审核|财务|仓库|收据|票据|提议|负责|账本|抄表|招标|附表|附件|负责人|现场人员|灌溉|工单|发票|值班表|签到簿|付款|安排|摊位|提现|前台",
    "textual_frame": r"栏目(?:预告|问答|来信)|(?:上|下)一[页栏期章]|[这那]一页|(?:纸|书|页)上的(?:折痕|字迹)|辨认出.{1,4}行字|隔行.{0,7}(?:写|画)|半[条页].{0,4}横线|下文|缺页|半截(?:文字|句子)|原文(?:提到|写到|有一句)",
    "explainer_query_frame": r"(?:栏目|科普)(?:预告|问答|来信)|(?:科学|实验)(?:来信|提问|疑问|小问号)",
    "routine_task": r"物业|值日|电话|放学|签到|签收|收租|租金|保安|门卫|排队|课本|账目|结账|号码|手续|路口|交费|水费|送货|进场|采购|搬运|门牌|日程|营业|散场|胶带|校产|报销|汇总表|编号|记账|服务台|抽测",
    "operational_record": r"运行记录|运营记录|工作记录|记录(?:记着|载明)|送货单|水费单|对账|编号|公布|登记|已发放|须于|按规定|补交|通知|签单|汇总表|统计表|补测|抄下",
    "civil_procedure": r"交接单|宣传图|图书馆借书|押金|订单|岗位|轮班|值班|营业执照|通知书|回访|转账|玻璃窗|打卡|车票|停车|检票|交接班|交接|通勤|登记|退票|主管道|管理员|督促|印刷|评选|征集",
    "performance_format": r"(?m)(?:^|[。！？；]\s*|[）)])(?:甲|乙|丙|朋友|母亲|父亲|女儿|儿子|[\u4e00-\u9fff]{2,3})[：:](?![“‘「])|[（(][^）)\n]{3,30}[）)]|[△◆]|导演|策展人|返场|剧目|乐队|合唱|独唱|编排|剧组|演员",
    "ordinary_resolution": r"原来是|才知道是|才知道原来|才看清|只是[^，。；]{1,10}(?:而已|的样子)|误以为|看起来(?:像|仿佛)|其实只(?:有|是)",
    "embedded_art": r"(?:书|诗|标题|报道|台词|对白|剧本|排练|排节目|演出|散场|后台|戏院|舞台|展厅|演员|朗读|汇演|插图|引文|戏剧|装饰|演戏|情节|台上|表演)(?:在|上|里|中|中提到|描写|里的|写的|说的|后)?|那句[“‘「]",
    "sensory_voice": r"我(?:记得|望着|站在|走到|看着|想着|听见|闻见|感到)|仿佛|不禁|似乎|斜阳|余晖|湿润|微微",
    "guide_to_reader": r"如果你|你是否|你可能|你也许|你有没有|你会发现|不妨|想象一下|试着|举个例子|我们先来",
    "explanatory_question": r"为[什甚]么|怎么回事|怎么做到的|是什么[让使]|到底.{0,12}[？?]|原理是[什甚]么",
    "causal_link": r"之所以|因为|因此|由于|所以|导致|使得|取决于|从而|这就是.{0,10}原因|这是因为",
    "definition": r"所谓|也叫|叫作|称为|又称|术语|指的是|即是|意味着|是指|指一种|指物体",
    "plain_restatement": r"换句话说|简单(?:地)?说|通俗(?:地)?说|打个比方|就像|类似于|可以把.{1,12}想成|好比",
    "scientific_process": r"吸收|释放|反射|折射|蒸发|凝结|对流|气压|电荷|振动|压缩|密度|磁场|热量|温差|加热|传播|光线|浓度|表面|转化|渗透|膨胀|收缩|繁殖|分解|沉积|转移|阻挡|水分|纤维|气流|海拔|摩擦|热传导|导热|压力|细胞|细菌|温度|波长|氧气|颗粒|材料|分子|液态|能量|轨道|引力|重力|物质|结构|适应|溶解|扩散|湿度|浮力|重心|电流|磁性|光合作用|气体交换|黏液|代谢|速度|施力|接触面积",
    "conditional_mechanism": r"(?:当|随着|如果|假如|若)[^，。；\n]{3,28}[，,][^。；\n]{0,14}(?:就|会|便|容易|可能)",
    "observable_comparison": r"比.{1,10}(?:更|高|低|快|慢)|相同条件|相比之下|相较于|两者|对照|越.{1,8}越|比起来|相比|相同的|比较(?:两个|几种|不同)|变化程度|[^。；，]{1,4}却(?:可能|较|更|常|没有|不)|[上下内外左右]两(?:端|层|侧)|有些[^。；，]{0,15}另一些",
    "material_relationship": r"(?:温度|密度|速度|湿度|重力|能量|压力|表面积|体积|重量|风力|热量|电流|气流)[^，。；]{0,15}(?:更[高低快慢大小]|不同|升高|降低|变化|稳定|增多|减少|会[和使让变])|(?:溶解|熔化|融化|蒸发|凝结|降温|升温|减速|增速)(?:成|得|后|会|时|更|过程|率|速度|是)|(?:减弱|增强|扩大|缩小|增加|减少)[^，。；]{0,4}(?:热量|水分|压力|影响|振动|风力|湿度|面积|速度|光线)",
    "technical_contrast": r"(?:通常|基本|几乎|一般|多半|往往|只有|并非|并不)[^，。；]{0,10}(?:保持|持续|稳定|明显|较[高低快慢]|更[高低快慢强弱]|[快慢强弱]|变小|变大|相比|相同|不同)|同样(?:温度|时间|大小|长度|重|厚)|相同(?:的)?(?:条件|材料|大小|方式|温度)|(?:散|流|散失|变化|转化|生成|长|融化|溶解|出现)得(?:[更较]?[快慢]|更[大高好低少多])",
    "specific_measurement": r"\d+(?:\.\d+)?\s?(?:%|％|℃|摄氏度|毫米|厘米|千米|公里|公斤|毫克|千克|赫兹|秒|分钟|毫秒|升|毫升|微米|纳米)",
    "experiment_or_observation": r"研究发现|实验|观测|观察到|测量|对照组|样本|模拟|重复|记录结果|数据表明|检测|调查发现",
    "limit_or_correction": r"并非|并不|常见误解|常被误认为|并不是|不等于|只有.{1,14}才|在.{1,14}条件下|可能是|仍需|未必|不代表",
    "technical_report": r"显著性|显著差异|显著提高|结果表明|置信区间|回归模型|本研究|基线组|定量|预处理|方差|随机分组|统计(?:学|量)|实验组|纳入标准|相关系数|误差|变量|模型参数|(?:图|表)\s?\d+",
    "event_reporting": r"记者|通讯员|本报|报道|接受采访|获悉|新闻",
    "attributed_source": r"据悉|据.{1,12}(?:介绍|通报|消息|发布)|有关部门|负责人|发布会|发言人",
    "event_time": r"近日|当地时间|本周[一二三四五六日]|于下月|在.{1,12}举行|于.{1,12}举行|[0-9]{1,2}月[0-9]{1,2}日",
    "argumentative_voice": r"笔者|在我看来|我们应该|值得.{1,5}(?:思考|注意)|由此可见|总而言之|可见|毋庸置疑|与其.{1,14}不如|呼吁",
    "promotional_voice": r"限量|立即(?:领取|购买)|优惠|赠送|专为|畅销|升级|购买|下单|官方旗舰",
    "instructions": r"第一步|第二步|第三步|步骤|准备好|请先|依次|切勿|操作方法|使用说明|注意事项|负责人员|(?:须|请|应当)[于在]|服务站|服务台|工作人员",
    "procedural_comparison": r"(?:换成|改用|换用|换一|另取|各取|分别|只把|同时|一端|另一端|另一边|反过来|同一)[^。；，]{1,13}|(?:先|再)[^。；，]{1,10}(?:看|测|比|称|记|倒出|挪开|放入|放上)",
    "process_chain": r"(?:沸腾|煮开|烧开|萌发|生长|耗散|氧化|沉淀|迁移|释放|扩散|溶解|融化|燃烧|凝结|孵化|导热|蒸发|冷却|加热|分解|蒸气|吸水|结晶|消耗)[^。；，]{0,10}(?:后|使|产生|变成|变为|增强|降低|脱落|形成|造成|成了|就会|时)|(?:先|接着|再|继而|随后)[^。；，]{0,9}(?:析出|散失|分解|转移|蒸发|形变|消耗|流动)",
    "generic_observation": r"有时(?:会|能|可)|(?:通常|一般|经常|往往|常见)[^。；，]{0,8}(?:会|能|是|可|比|有|没有)|(?:有些|某些)[^。；，]{1,8}(?:会|不|能|由于|将)|(?:并|其实)不(?:是|表明|意味着)|不(?:会|一定)都|(?:可|能)以看(?:见|到|出)",
    "unresolved_reference": r"(?:^|[。！？；]\s*)[^，。！？]{0,6}(?:已经|依然|仍然|照旧|原处|那[把只件个副道条处人张座面])|(?:看了.{1,4}一眼|没有坐下|一同走了|还留在原处)",
}
_PATTERNS = {name: re.compile(pattern) for name, pattern in _OBSERVATIONS.items()}
_LEXICAL_RUN = re.compile(r"[\u3400-\u9fff]+|[a-zA-Z]{2,}")
_SCENE_BOUNDARY = re.compile(r"[。！？!?；;\n]+")
_DOCUMENT_FRAME = re.compile(r"(?:书里|诗里|台词|引文|原句|引用|演出|排练|改编|展览|展厅|画[^，。]{0,5}成|讲述|故事里|标题)")
_QUOTE = re.compile(r"[“「‘《][^”」’》\n]{3,110}[”」’》]")
_SCENE = re.compile(r"[^。！？!?\n]+(?:[。！？!?]+|$)")
_FIGURATIVE = re.compile(r"(?:像是?|好比|犹如|仿佛|宛如|如同|近似于|酷似|乍一看像|乍看像|比作)[^，。！？；\n]{3,32}")
_NAMING = re.compile(r"(?:叫做|叫作|喊作|称作|戏称|喻为|起名(?:为)?|绰号是|名为|称为)\s*[“「‘][^”」’\n]{2,45}[”」’]|[“「‘][^”」’\n]{2,30}[”」’](?:是|指)(?:主办方|组织者|展品|一种|代号|招牌|游戏|土话|节目|俗称)")
_AMBIENT_METAPHOR = re.compile(rf"(?:{_OBJECT}|铁皮|雾气|河流|大地|落叶|薄雾|暮色|长河|树林|潮水|树皮|海面)(?:的)?(?:嗓子|喉咙|瘦骨|舌头|瞳孔|皮肤)|(?:日光|暮光|薄雾|雾|影子|时间|暮色)(?:缝在|搭在|挂在|铺在)[^，。！？；\n]{{2,16}}")
_DEFAULT_ENCODER = object()

_FANTASY_ACTS = {
    "inanimate_agency", "unusual_ability", "fantastical_role", "concretized_abstract",
    "impossible_premise", "animal_human_practice", "impossible_setting",
}
_GROUNDED_ACTS = {
    "realistic_relationship", "routine_task", "ordinary_resolution", "civil_procedure",
    "operational_record", "performance_format", "event_reporting", "attributed_source",
    "human_social_acts", "domestic_material_action", "human_remembrance", "documented_activity",
}
_ANALYTIC_ACTS = {
    "scientific_process", "material_relationship", "causal_link", "technical_contrast",
    "procedural_comparison", "process_chain", "generic_observation", "observable_comparison",
    "definition", "limit_or_correction", "conditional_mechanism", "experiment_or_observation",
}
_NARRATIVE_ARC = {"story_opening", "story_sequence", "story_goal", "story_resolution", "direct_speech"}
_REFERENCE_WORK = re.compile(
    r"修理|校准|卸(?:货|配件)|换下|备件|库房|调动|调剂|工资|煤气费|清单|展签|码头|收缆|停靠|出航|"
    r"卷宗|工位|工单|履历|检修|购票|值勤|排班|对讲|分机|物业|影片|剪辑|台账|名称|招牌|"
    r"露台|盆栽|盆底|花盆|摘(?:下|了|取)|挪(?:到|去)|育苗|浇水|冲洗|擦拭|车窗|挡风玻璃"
)
_REFERENCE_LITERAL_ROLE = re.compile(
    r"(?:货物|用品|材料|设备|仪器|器具|苗木|植物|蔬果|藏品|文件|票据|素材|代号|信号|放电|"
    r"车|船|轮|桥|影|珠|镜|苗|菜|本|函|图|单|仓|牌|键|铃|声|灯|箱|桶|表|泵|机|房|馆|院|店|屋|栈)$"
)
_REFERENCE_ENACTED = re.compile(
    r"(?:给|替|帮)(?:枯木|月亮|星星|太阳|影子|倒影|彩虹|春天|秋天|黎明|风儿)(?:缝|擦|戴|穿|写|洗|梳|送)|"
    rf"(?:看门|记账|巡夜|掌舵|收税)(?:的)?(?:{_ANIMAL})"
)


@dataclass
class _Document:
    features: dict[str, float]
    spans: dict[str, list[tuple[int, int]]]
    size: int
    segments: int
    reference_mappings: tuple[Reference, ...] = ()


def _positive_episode_regions(document, text, family, corroboration):
    """Return short contiguous scenes with both a signal and supporting action."""
    sentences = [match.span() for match in _SCENE.finditer(text) if match.group().strip()]
    if len(sentences) < 3:
        return []
    cues = [(key, span) for key in family for span in document.spans.get(key, [])]
    links = [(key, span) for key in corroboration for span in document.spans.get(key, [])]
    regions = []
    for index, (start, _) in enumerate(sentences[:-1]):
        end = sentences[min(index + 1, len(sentences) - 1)][1]
        local_cues = [(key, span) for key, span in cues if start <= span[0] < end]
        local_links = [(key, span) for key, span in links if start <= span[0] < end]
        if len(set(span for _, span in local_cues)) < 2:
            continue
        if not local_links and len(set(key for key, _ in local_cues)) < 2:
            continue
        regions.append((len(local_cues) + 0.35 * len(local_links), start, end, local_cues))
    regions.sort(key=lambda region: (-region[0], region[1]))
    return regions[:3]


def _grounded_article(document):
    """Mark sustained human activity whose described agents remain human."""
    keys = _GROUNDED_ACTS.intersection(document.spans)
    if "mapping_grounded_activity" in document.spans:
        return True
    if len(keys) < 2 or _FANTASY_ACTS.intersection(document.spans):
        return False
    spans = sorted({span for key in keys for span in document.spans[key]})
    minimum = 5 if "figurative_language_in_human_activity" in document.spans else 6
    return len(spans) >= minimum and spans[-1][1] - spans[0][0] >= 50


def _fit_grounded_contrast(rows):
    article_labels = {body: label for document, label, _, body in rows if _grounded_article(document)}
    matching = Counter(article_labels.values())
    seen = Counter(label for _, label, _, _ in rows)
    if sum(matching.values()) < 5:
        return 0.0, set()
    # Estimate how informative this group of observations was among the
    # teacher's positive and negative examples, using a balanced prior.
    rates = {label: (matching[label] + 1.5) / (seen[label] + 3) for label in (True, False)}
    return max(-0.75, min(0.75, 0.57 * log(rates[True] / rates[False]))), set(article_labels)


def _document(text, *, reference_mapping=True):
    spans = {}
    features = {}
    frames = [match.span() for match in _DOCUMENT_FRAME.finditer(text)]
    framed_quotes = [match.span() for match in _QUOTE.finditer(text)
                     if any(abs(frame_end - match.start()) <= 20 or abs(match.end() - frame_start) <= 20
                            for frame_start, frame_end in frames)]
    figures = [match.span() for pattern in (_FIGURATIVE, _NAMING, _AMBIENT_METAPHOR) for match in pattern.finditer(text)]
    mappings = tuple(contextual_references(text)) if reference_mapping else ()
    if mappings:
        precise_quotes = {ref.quote_span: ref.usage for ref in mappings if ref.quote_span}
        framed_quotes = sorted({
            span for span in framed_quotes
            if not any(start <= span[0] < end and usage != "unresolved_quote"
                       for (start, end), usage in precise_quotes.items())
        } | {
            span for span, usage in precise_quotes.items() if usage in {"embedded_quote", "work_title"}
        })
        figures = sorted(set(figures) | {
            ref.form_span for ref in mappings
            if ref.usage in {"simile", "metaphorical_predicate"}
            and not any(start <= ref.form_span[0] < end for start, end in figures)
        })
    embedded_spans = framed_quotes + figures
    bound_names = [ref.form_span for ref in mappings
                   if ref.referent_span is not None and ref.usage in {
                       "name", "definition", "bound_name", "inscribed_name", "named_place",
                   }]
    if mappings:
        for match in _REFERENCE_ENACTED.finditer(text):
            if not any(left <= match.start() < right for left, right in embedded_spans + bound_names):
                spans.setdefault("inanimate_agency", []).append(match.span())
    for name, pattern in _PATTERNS.items():
        matches = [match.span() for match in pattern.finditer(text)
                   if name not in _FANTASY_ACTS or not any(start <= match.start() < end for start, end in embedded_spans)]
        if name == "impossible_premise":
            matches = [(start, end) for start, end in matches
                       if not any(left <= start and end <= right for left, right in bound_names)]
        if name in spans:
            matches = sorted(set(matches) | set(spans[name]))
        if matches:
            spans[name] = matches[:12]
            regions = len({start // 55 for start, _ in matches})
            features[name] = 1.0 + 0.26 * min(len(matches) - 1, 4) + 0.12 * min(regions - 1, 4)

    if framed_quotes:
        spans["quoted_or_staged_material"] = framed_quotes[:8]
        features["quoted_or_staged_material"] = 1.0 + 0.3 * min(len(framed_quotes) - 1, 3)
    fantasy = _FANTASY_ACTS.intersection(spans)
    grounded = _GROUNDED_ACTS.intersection(spans)
    if mappings and not fantasy:
        supported = [ref for ref in mappings
                     if ref.usage in {"name", "definition", "metaphorical_predicate", "inscribed_name", "named_place"}
                     and ref.referent_span and _REFERENCE_LITERAL_ROLE.search(text[slice(*ref.referent_span)])]
        local_activity = [match.span() for match in _REFERENCE_WORK.finditer(text)]
        outside = {span for key in grounded for span in spans[key]} | set(local_activity)
        if supported and len(outside) >= 3:
            left = min(start for start, _ in outside)
            right = max(end for _, end in outside)
            if right - left >= 34 and _SCENE_BOUNDARY.search(text, left, right):
                spans["mapping_grounded_activity"] = sorted(outside)[:12]
                features["mapping_grounded_activity"] = 1.0
    if figures:
        feature = "figurative_language_in_human_activity" if len(grounded) >= 2 and not fantasy else "figurative_language"
        spans[feature] = sorted(figures)[:12]
        features[feature] = 1.0 + 0.25 * min(len(figures) - 1, 4)
    for name, family, minimum in (("grounded_scenes", _GROUNDED_ACTS, 2), ("analytic_exposition", _ANALYTIC_ACTS, 2)):
        matched = family.intersection(spans)
        if len(matched) < minimum:
            continue
        source_spans = sorted({span for feature in matched for span in spans[feature]})
        if len(source_spans) < 3:
            continue
        feature = name if fantasy else name + "_without_fantasy"
        features[feature] = 1.0 + 0.20 * min(len(matched) - minimum, 4)
        spans[feature] = source_spans[:12]

    lexical = defaultdict(list)
    size = 0
    for match in _LEXICAL_RUN.finditer(text):
        run = match.group().lower()
        size += len(run)
        if not run.isascii():
            for length in (2, 3):
                for offset in range(len(run) - length + 1):
                    key = "char:" + run[offset : offset + length]
                    positions = lexical[key]
                    if len(positions) < 3:
                        start = match.start() + offset
                        positions.append((start, start + length))
    for key, positions in lexical.items():
        features[key] = 1.0 + 0.30 * (len(positions) - 1)
        spans[key] = positions
    segments = sum(bool(segment.strip()) for segment in _SCENE_BOUNDARY.split(text))
    return _Document(features, spans, size, segments, mappings)


def _vector(document, vocabulary):
    style = {}
    lexical = {}
    for key, value in document.features.items():
        if not key.startswith("char:"):
            style[key] = value
        elif key in vocabulary:
            lexical[key] = value
    result = {}
    for group, group_weight, floor in ((style, 1.0, 3.0), (lexical, 0.40, 5.0)):
        norm = max(floor, sqrt(sum(value * value for value in group.values())))
        result.update((key, group_weight * value / norm) for key, value in group.items())
    return result


def _dot(first, second):
    if len(first) > len(second):
        first, second = second, first
    return sum(value * second.get(key, 0.0) for key, value in first.items())


def _fit(rows, vocabulary):
    """Fit balanced L2-regularized least squares using sparse coordinate updates."""
    counts = Counter(label for _, label, _, _ in rows)
    vectors = [_vector(document, vocabulary) for document, _, _, _ in rows]
    weights = [len(rows) / (2 * counts[label]) for _, label, _, _ in rows]
    targets = [1.0 if label else -1.0 for _, label, _, _ in rows]
    residuals = targets.copy()
    columns = defaultdict(list)
    for index, vector in enumerate(vectors):
        for key, value in vector.items():
            columns[key].append((index, value))

    learned = dict.fromkeys(sorted(columns), 0.0)
    regularization = 0.35
    bias = 0.0
    for _ in range(50):
        step = sum(weight * residual for weight, residual in zip(weights, residuals)) / len(rows)
        bias += step
        residuals = [residual - step for residual in residuals]
        change = abs(step)
        for key in learned:
            entries = columns[key]
            curvature = regularization + sum(weights[index] * value * value for index, value in entries)
            gradient = sum(weights[index] * value * residuals[index] for index, value in entries)
            step = (gradient - regularization * learned[key]) / curvature
            learned[key] += step
            change = max(change, abs(step))
            for index, value in entries:
                residuals[index] -= step * value
        if change < 1e-6:
            break
    return bias, learned, vectors


def _cosine(first, second):
    return sum(left * right for left, right in zip(first, second))


def _fit_semantics(rows, encodings):
    """Fit a separate linear ridge model on centered whole-article embeddings."""
    if not encodings:
        return None
    vectors = [encodings[body] for _, _, _, body in rows]
    # Equal total class weights keep the learned threshold independent of the
    # teacher's ratio of positive to negative examples, as in the sparse fit.
    counts = Counter(label for _, label, _, _ in rows)
    weights = [len(vectors) / (2 * counts[label]) for _, label, _, _ in rows]
    center = [sum(weight * value for weight, value in zip(weights, column)) / len(vectors)
              for column in zip(*vectors)]
    scales = [sqrt(weight) for weight in weights]
    centered = [tuple(scale * (value - mean) for value, mean in zip(vector, center))
                for vector, scale in zip(vectors, scales)]
    size = len(vectors)
    targets = [scale if label else -scale for scale, (_, label, _, _) in zip(scales, rows)]
    try:
        import numpy as np
    except ImportError:
        coefficients = _ridge_without_numpy(centered, targets)
    else:
        design = np.asarray(centered, dtype=float)
        outputs = np.asarray(targets, dtype=float)
        dimension = design.shape[1]
        if size <= dimension:
            weights = np.linalg.solve(design @ design.T + 0.45 * np.eye(size), outputs)
            coefficients = tuple((design.T @ weights).tolist())
        else:
            matrix = design.T @ design + 0.45 * np.eye(dimension)
            coefficients = tuple(np.linalg.solve(matrix, design.T @ outputs).tolist())
    return coefficients, -_cosine(center, coefficients), vectors


def _ridge_without_numpy(centered, targets):
    size = len(centered)
    # Cholesky decomposition and substitution solve the regularized Gram system.
    # The positive diagonal shift keeps the system invertible with redundant examples.
    factor = [[0.0] * size for _ in centered]
    for i, first in enumerate(centered):
        for j in range(i + 1):
            value = _cosine(first, centered[j]) - sum(factor[i][k] * factor[j][k] for k in range(j))
            factor[i][j] = sqrt(value + 0.45) if i == j else value / factor[j][j]
    intermediate = [0.0] * size
    for i, target in enumerate(targets):
        intermediate[i] = (target - sum(factor[i][j] * intermediate[j] for j in range(i))) / factor[i][i]
    solution = [0.0] * size
    for i in reversed(range(size)):
        solution[i] = (intermediate[i] - sum(factor[j][i] * solution[j] for j in range(i + 1, size))) / factor[i][i]
    return tuple(sum(weight * value for weight, value in zip(solution, column)) for column in zip(*centered))


def _assessment(reason, score=0.0):
    return {"verdict": "unknown", "reason": reason, "score": round(score, 6), "evidence": [], "supporting_examples": []}


def _example(id, label, body, similarity, semantic_similarity=0.0):
    return {"id": id, "label": label, "similarity": round(similarity, 6),
            "semantic_similarity": round(semantic_similarity, 6), "excerpt": body[:90], "excerpt_truncated": len(body) > 90}


class ArticleGenreMemory:
    """Learn from article bodies paired with boolean genre observations.

    SQLite persists revisions. Opening the database reconstructs the same
    model, and savepoint writes respect a transaction already open by the caller.
    """

    def __init__(self, conn: sqlite3.Connection, *, semantic_encoder=_DEFAULT_ENCODER, reference_mapping=True):
        self._conn = conn
        self._concept_catalog = ArticleConceptCatalog(conn)
        self._cached_rows = None
        self._models = {}
        self._reference_mapping = reference_mapping
        if semantic_encoder is _DEFAULT_ENCODER:
            try:
                from .article_semantics import get_article_encoder
            except ImportError:
                semantic_encoder = None
            else:
                semantic_encoder = get_article_encoder()
        self._encoder = semantic_encoder
        self._encoder_dimension = None
        self._lesson_encodings = {}
        conn.execute(
            """CREATE TABLE IF NOT EXISTS article_genre_lessons (
                revision INTEGER PRIMARY KEY,
                lesson_id TEXT NOT NULL,
                body TEXT NOT NULL,
                fairy_tale INTEGER CHECK (fairy_tale IN (0, 1)),
                popular_science INTEGER CHECK (popular_science IN (0, 1)),
                CHECK (fairy_tale IS NOT NULL OR popular_science IS NOT NULL)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS article_genre_lesson_revision "
            "ON article_genre_lessons(lesson_id, revision)"
        )

    def _encode(self, texts):
        if not texts or self._encoder is None:
            return {}
        encoded = list(self._encoder.encode_many(texts))
        if len(encoded) != len(texts):
            raise ValueError("semantic encoder returned a different number of articles")
        result = {}
        for text, vector in zip(texts, encoded):
            values = tuple(float(value) for value in vector)
            if self._encoder_dimension is None:
                self._encoder_dimension = len(values)
            if not values or len(values) != self._encoder_dimension or any(not isfinite(value) for value in values):
                raise ValueError("semantic encoder must return finite vectors of a consistent nonzero dimension")
            norm = sqrt(sum(value * value for value in values))
            result[text] = tuple(value / norm for value in values) if norm else values
        return result

    def teach(self, id, text, labels):
        if not isinstance(id, str) or not id.strip():
            raise ValueError("lesson ID must be a nonempty string")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("lesson text must be a nonempty string")
        if (not isinstance(labels, Mapping) or not labels or not set(labels).issubset(FACETS)
                or any(type(value) is not bool for value in labels.values())):
            raise ValueError("provide at least one supported genre facet with a boolean label")
        self._conn.execute("SAVEPOINT article_genre_teach")
        try:
            previous = self._conn.execute(
                "SELECT body, fairy_tale, popular_science FROM article_genre_lessons "
                "WHERE lesson_id = ? ORDER BY revision DESC LIMIT 1", (id,)
            ).fetchone()
            if previous is not None and previous[0] != text:
                raise ValueError("lesson ID already refers to a different article body")
            current = (text, *(
                int(labels[facet]) if facet in labels else previous[index] if previous is not None else None
                for index, facet in enumerate(FACETS, start=1)
            ))
            if previous is None or tuple(previous) != current:
                self._conn.execute(
                    "INSERT INTO article_genre_lessons(lesson_id, body, fairy_tale, popular_science) VALUES (?, ?, ?, ?)",
                    (id, *current),
                )
        except BaseException:
            self._conn.execute("ROLLBACK TO SAVEPOINT article_genre_teach")
            self._conn.execute("RELEASE SAVEPOINT article_genre_teach")
            raise
        self._conn.execute("RELEASE SAVEPOINT article_genre_teach")

    def _load(self):
        rows = tuple(tuple(row) for row in self._conn.execute(
            """SELECT lesson_id, body, fairy_tale, popular_science FROM article_genre_lessons
            WHERE revision IN (SELECT MAX(revision) FROM article_genre_lessons GROUP BY lesson_id)
            ORDER BY lesson_id"""
        ))
        if rows == self._cached_rows:
            return
        grouped = defaultdict(list)
        for id, body, *labels in rows:
            grouped[body.strip()].append((id, labels))
        documents = {body: _document(body, reference_mapping=self._reference_mapping) for body in grouped}
        self._lesson_encodings.update(self._encode([body for body in grouped if body not in self._lesson_encodings]))
        models = {}
        for facet_index, facet in enumerate(FACETS):
            examples = []
            conflicts = {}
            for body, duplicates in grouped.items():
                labeled = [(id, bool(labels[facet_index])) for id, labels in duplicates if labels[facet_index] is not None]
                if not labeled:
                    continue
                labels = {label for _, label in labeled}
                ids = tuple(id for id, _ in labeled)
                if len(labels) > 1:
                    conflicts[body] = [
                        _example(id, label, body, 1.0)
                        for id, label in labeled
                    ]
                else:
                    examples.append((documents[body], labels.pop(), ids, body))
            counts = Counter(label for _, label, _, _ in examples)
            vocabulary = {
                key for key, count in Counter(
                    key for document, _, _, _ in examples for key in document.features if key.startswith("char:")
                ).items() if count >= 2
            }
            model = None
            if min(counts[False], counts[True]) >= 2:
                model = (_fit(examples, vocabulary), _fit_semantics(examples, self._lesson_encodings),
                         _fit_grounded_contrast(examples) if facet == "fairy_tale" else (0.0, set()))
            models[facet] = (examples, conflicts, vocabulary, model)
        self._models = models
        self._cached_rows = rows

    def list_genre_concepts(self):
        return self._concept_catalog.concepts()

    def get_genre_concept(self, concept_id):
        return next((concept for concept in self.list_genre_concepts() if concept["id"] == concept_id), None)

    def define_genre_alias(self, form, concept_id, *, context=None, language=None):
        return self._concept_catalog.define_alias(form, concept_id, context=context, language=language)

    def resolve_genre_alias(self, form, *, context=None):
        return self._concept_catalog.resolve(form, context=context)

    def assess_named_facet(self, text, form, *, designation_context=None, article_id=None):
        """Ask the trained facet addressed by a designation in this context."""
        resolution = self.resolve_genre_alias(form, context=designation_context)
        facet = next((key for key, id in FACET_CONCEPT_IDS.items() if id == resolution["concept_id"]), None)
        assessment = None
        if facet is not None:
            candidate = self.assess(text, article_id=article_id)["facets"][facet]
            if candidate["reason"] != "insufficient_teaching":
                assessment = candidate
        return {"resolution": resolution, "assessment": assessment}

    def assess(self, text, context=LITERAL_CONTEXT, *, article_id=None):
        """Assess an article, accepting a source ID to distinguish identical copies."""
        if not isinstance(text, str):
            raise TypeError("article text must be a string")
        self._load()
        scope = article_scope(text, article_id)
        concepts = {concept["id"]: concept for concept in self.list_genre_concepts()}
        result = {
            "context": context, "taught_samples": len(self._cached_rows), "facets": {},
            "article_id": scope, "reference_mappings": [], "referent_objects": {},
            "facet_concepts": {facet: concepts[id] for facet, id in FACET_CONCEPT_IDS.items()},
        }
        if context != LITERAL_CONTEXT:
            result["facets"] = {
                facet: {**_assessment("unsupported_context"), "concept_id": FACET_CONCEPT_IDS[facet]}
                for facet in FACETS
            }
            return result
        document = _document(text, reference_mapping=self._reference_mapping)
        result["reference_mappings"], result["referent_objects"] = project_references(text, document.reference_mappings, scope)
        body = text.strip()
        semantics = self._lesson_encodings.get(body)
        if semantics is None and document.size >= 24 and any(model is not None for _, _, _, model in self._models.values()):
            semantics = self._encode([body]).get(body)
        for facet, (examples, conflicts, vocabulary, model) in self._models.items():
            assessment = self._assess_facet(text, document, examples, conflicts, vocabulary, model, semantics or (), facet)
            result["facets"][facet] = {**assessment, "concept_id": FACET_CONCEPT_IDS[facet]}
        return result

    def _assess_facet(self, text, document, examples, conflicts, vocabulary, model, semantic, facet):
        if text.strip() in conflicts:
            result = _assessment("contradictory_teaching")
            result["supporting_examples"] = conflicts[text.strip()]
            return result
        if model is None:
            return _assessment("insufficient_teaching")
        if document.size < 24 or (document.size < 45 and document.segments < 2):
            return _assessment("insufficient_article_text")

        (bias, learned, vectors), semantic_model, (learned_grounded_contrast, grounded_examples) = model
        vector = _vector(document, vocabulary)
        contributions = {
            key: value * learned[key] for key, value in vector.items() if key in learned
        }
        semantic_score = None
        semantic_references = [()] * len(vectors)
        if semantic and semantic_model is not None:
            coefficients, semantic_bias, semantic_references = semantic_model
            semantic_score = _cosine(semantic, coefficients) + semantic_bias
        structure_score = bias + sum(contributions.values())
        supporting = sorted(
            ((_dot(vector, reference), _cosine(semantic, semantic_reference), label, ids[0], body)
             for (_, label, ids, body), reference, semantic_reference in zip(examples, vectors, semantic_references)),
            key=lambda match: (-(match[0] + 0.6 * match[1]), match[3]),
        )
        by_label = {label: [item for item in supporting if item[2] == label] for label in (False, True)}
        class_affinity = {label: sum(item[0] + 0.6 * item[1] for item in matches[:4]) / len(matches[:4])
                          for label, matches in by_label.items()}
        neighbor_score = 0.65 * (class_affinity[True] - class_affinity[False])
        evidence_scale = 1.0 if semantic_score is None else 0.30
        score = evidence_scale * (structure_score + neighbor_score) + (semantic_score or 0.0)
        grounded_score = learned_grounded_contrast if _grounded_article(document) else 0.0
        score += grounded_score
        regions = []
        episode_score = 0.0
        if -0.36 <= score < 0.27:
            family, corroboration = (_FANTASY_ACTS, _NARRATIVE_ARC) if facet == "fairy_tale" else (
                _ANALYTIC_ACTS - {"scientific_process"}, {"scientific_process", "material_relationship", "process_chain"}
            )
            regions = _positive_episode_regions(document, text, family, corroboration)
            if regions:
                body_regions = [text[start:end].strip() for _, start, end, _ in regions]
                encodings = self._encode(body_regions) if semantic_score is not None else {}
                values = []
                for body_region in body_regions:
                    local = _vector(_document(body_region, reference_mapping=self._reference_mapping), vocabulary)
                    structural = bias + _dot(local, learned)
                    if encodings:
                        meaning = _cosine(encodings[body_region], coefficients) + semantic_bias
                        structural = evidence_scale * structural + meaning
                    values.append(structural)
                winner = max(range(len(values)), key=values.__getitem__)
                # A coherent passage can add positive support, capped to keep a
                # weak passage from overturning a clear whole-article signal.
                episode_score = min(max(0.0, values[winner] - 0.10) * 0.70, 0.34)
                regions = [regions[winner]]
                score += episode_score
        outcome = score > 0.0
        evidence = []
        for key, contribution in sorted(contributions.items(), key=lambda item: (-abs(item[1]), item[0])):
            if abs(contribution) < 0.018:
                continue
            positions = document.spans[key]
            independently_located = [(start, end) for start, end in positions
                                     if not any(start < item["end"] and item["start"] < end for item in evidence)]
            if not independently_located:
                continue
            start, end = independently_located[0]
            distinct_occurrences = sum(other_start // 55 != start // 55 for other_start, _ in independently_located)
            evidence.append({
                "feature": key, "text": text[start:end], "start": start, "end": end,
                "contribution": round(evidence_scale * contribution, 6), "occurrences_in_other_regions": distinct_occurrences,
            })
            if len(evidence) == 8:
                break

        result = _assessment("mixed_or_weak_evidence", score)
        result["evidence"] = evidence
        result["supporting_examples"] = [
            _example(id, label, body, similarity, semantic_similarity)
            for similarity, semantic_similarity, label, id, body in supporting[:6]
            if similarity > 0.0 or semantic_similarity > 0.0
        ]
        result["score_components"] = {"article_features": round(evidence_scale * structure_score, 6),
                                      "whole_article_semantics": round(semantic_score, 6) if semantic_score is not None else None,
                                      "lesson_contrast": round(evidence_scale * neighbor_score, 6),
                                      "grounded_activity_contrast": round(grounded_score, 6),
                                      "local_episode": round(episode_score, 6)}
        if grounded_score:
            result["grounded_examples"] = [
                _example(id, label, body, similarity, semantic_similarity)
                for similarity, semantic_similarity, label, id, body in supporting
                if label == (grounded_score > 0) and body in grounded_examples
            ][:3]
        if episode_score > 0:
            _, start, end, cues = regions[0]
            result["evidence"].append({"feature": "local_episode", "text": text[start:end], "start": start, "end": end,
                                       "contribution": round(episode_score, 6), "observations": sorted({key for key, _ in cues})})
        features = document.spans.keys()
        anchors = _FANTASY_ACTS | _GROUNDED_ACTS | _ANALYTIC_ACTS | {
            "story_opening", "story_resolution", "instructions", "explainer_query_frame", "mapping_grounded_activity",
        }
        fragment_like = "unresolved_reference" in features or (document.segments <= 3 and document.size < 85)
        if facet == "fairy_tale" and document.size < 110 and fragment_like and not anchors.intersection(features):
            result["reason"] = "fragment_without_work_structure"
            return result
        if (facet == "fairy_tale" and len(document.spans.get("textual_frame", ())) >= 2
                and "explainer_query_frame" not in features and not (_NARRATIVE_ARC | _FANTASY_ACTS).intersection(features)
                and _QUOTE.search(text)):
            result["reason"] = "fragment_without_work_structure"
            return result
        supporting_style = [(key, abs(value)) for key, value in contributions.items()
                            if key in document.spans and not key.startswith("char:") and (value > 0) == outcome]
        matching_style = sum(value >= 0.025 for _, value in supporting_style)
        style_strength = sum(value for _, value in supporting_style)
        region_support = any(value >= 0.18 and len({start // 55 for start, _ in document.spans[key]}) >= 2
                             for key, value in supporting_style)
        sufficient_structure = style_strength >= 0.16 and (matching_style >= 2 or region_support)
        sufficient_semantics = (semantic_score is not None and abs(semantic_score) >= 0.10 and (semantic_score > 0) == outcome
                                and max(item[1] for item in by_label[outcome]) >= 0.52)
        local_support = max(item[0] + 0.6 * item[1] for item in by_label[outcome])
        threshold = 0.13 if semantic_score is not None else 0.18
        sufficient_episode = episode_score >= 0.11 and outcome
        sufficient_grounded = abs(grounded_score) >= 0.18 and (grounded_score > 0) == outcome
        if abs(score) >= threshold and local_support >= 0.10 and (sufficient_structure or sufficient_semantics or sufficient_episode or sufficient_grounded):
            result.update(verdict="yes" if outcome else "no",
                          reason="learned_local_episode" if sufficient_episode else
                          "learned_grounded_activity" if sufficient_grounded else
                          "learned_article_semantics" if sufficient_semantics else "learned_article_features")
        return result
