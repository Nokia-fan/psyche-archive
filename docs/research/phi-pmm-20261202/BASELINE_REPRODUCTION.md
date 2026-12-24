# 三个可重复的小对照

均已在本机执行。确定性运算，无随机种子。前两项固定历史或输入。第三项是合成的标准期望效用基线。完整 PMM 服务、论文 E01–E05、旧版 Φ 的持续运行均未在本轮复现。

## 五关游戏的单项消融

在 Φ 根目录用 Python 3 运行下段代码。需要本机受保护的正式记录。选择行已经绑定首测，全解获得固定的 0.08 加分。只扣这笔分，候选及历史固定。五轮第二名都是等待，扣分后全部反超。二次检验仍低于全解 0.11915 至 0.12627。这个局部结果提示单独移除全解加分不足以促成追测。失去加分后的真实后续轨迹未知。

```python
import json,sqlite3,hashlib
from pathlib import Path
b=Path("runtime_data/phi-overnight-20261202")
j=json.loads((b/"game-followup-observed.json").read_text("utf8"))
d=(b.parent/"language-calibration/instance/db/psyche_history.db").resolve()
with sqlite3.connect(d.as_uri()+"?mode=ro",uri=True) as c:
 for m in j['menus'].values():
  for x in m['closing_choices']:
   e=json.loads(c.execute("select detail_json from kernel_transitions where rowid=? and session_id='sess_web_local_bot_local_user'",(x['row'],)).fetchone()[0])
   assert e['choice']['offer']['probe_source'] and e['choice']['kind']=='study_investigation'
   print(m['level'],x['row'],round(x['gap']-.08,6),e['alternatives'][1]['kind'], e['alternatives'][1]['score']>x['winner_score']-.08)
for name in ['subject_dynamics','study_activities','private_study','subject_works','repeated_effort','virtual_touch']:
 f=Path('psyche',name+'.py');print(name,hashlib.sha256(f.read_bytes()).hexdigest())
```

前五行依次为关号、选择行、扣分后全解领先追测的分差、原第二名、是否反超。其后是本轮局部源码指纹。

```text
343 74062 0.119785 wait True
344 74817 0.121468 wait True
345 75479 0.120281 wait True
346 76365 0.126274 wait True
347 76618 0.119149 wait True
subject_dynamics b314ae60b58fdc7670fc3a28cbbf1ca2fff44b16f705dece7d2a39d2d0dfa12b
study_activities 4913dd44459ffb8d8bd118c685a59632a7a1159d181231ab43176b8d451bd3c1
private_study b825fe63ab0c269bbb35128679b07b020836d604d4c1666128baa6e4c9ab6c70
subject_works 8b23c16bf1bb785bfdb70f04c38180fc227bfd0d3e0d7893f3b0b0ddfe8ca0bb
repeated_effort d300c6b046151e322ea509ea5a9903b510946885f0f80b9ebfdf36c564a14a52
virtual_touch 0bdb3e72d8dc4e71c615e97d966677ce896cb4b8950d1cb6b2acf98ecb8d0b49
```

12 月 1 日旧评分可按报告所给的固定候选移除熟练项重排。若要重跑历史版本，须有当时完整源码、输入和初始状态。当前六个指纹只能核查本次局部实现，旧版的 44 轮重排保留为历史报告。

## 话题去重对措辞的敏感性

只载入已检查的两个纯函数。实际提案分支以 0.55 为查重线。两句都想改节奏的说法重合度为 0。两句目的不同却有共同开头的说法重合度为 2/3。这个反例只作用于话题字段的过滤环节。上游模型生成的话题名称也会影响结果。

```python
from pathlib import Path
import ast,re,hashlib,json
root=Path('E:/Phi-research/HuaiAn-Dreamer')
source=(root/'persona/expression_drive.py').read_text('utf8')
ns={'re':re}
nodes=[n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name in ['_topic_S','topic_overlap']]
exec(compile(ast.Module(body=nodes,type_ignores=[]),'two-functions','exec'),ns)
for a,b in [('我想修改这首曲子的节奏','我打算给这段音乐换个拍子'),('我想今天和你一起修改旋律','我想今天和你一起研究星图')]:
 print(a,b,ns['topic_overlap'](a,b))
rows=json.loads((root/'SOURCE_MANIFEST.json').read_text('utf8'))['files']
print('manifest',len(rows),sum(hashlib.sha256((root/x['path']).read_bytes()).hexdigest()!=x['sha256'] for x in rows))
```

## 最小信息购买模型

两个隐藏状态等概率。判对获得 v，判错为零。可直接猜、付 0.1 取得正确率 p 的对称信号后作答、付 c 确知后作答。三项是互斥的一步选项，p 至少为 0.5。输出索引 0、1、2 依次为直接猜、局部检验、全解。

```python
for v,p,c in [(1,.8,.05),(1,.8,.4),(.1,.8,.4),(1,.5,.4),(1,.5,.7)]:
 scores=[.5*v,p*v-.1,v-c]
 print(v,p,c,[round(s,3) for s in scores],scores.index(max(scores)))
```

五组结果依次是全解、局部检验、直接猜、全解、直接猜。只改变全解成本、结果价值和证据质量，静态规则就能产生切换。独立动机状态必须在中断、恢复或目标变化上提供额外收益，才能支持引入它。
