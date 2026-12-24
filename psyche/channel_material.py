"""Separate a channel card's displayed material from transport JSON and speech."""
import json


def message_text(payload):
    """Decode displayed speech once, including mirrored Markdown/text parts."""
    parts=payload.get('message')
    if not isinstance(parts,list):return payload.get('raw_message') or parts or ''
    result=[];markdown=set()
    for part in parts:
        if not isinstance(part,dict):continue
        kind=part.get('type');data=part.get('data',{})
        if kind=='markdown':
            text=data.get('content') or data.get('text') or ''
            if text:result.append(text);markdown.add(text)
        elif kind=='text':
            text=data.get('text','')
            if text not in markdown:result.append(text)
        elif kind=='image':result.append('[收到图片；尚未观察其视觉内容]')
        elif kind in ('record','video'):result.append('[收到'+kind+'附件；尚未解析内容]')
    return ''.join(result) or payload.get('raw_message') or ''


def attachments_only(payload):
    parts=payload.get('message')
    if isinstance(parts,list):parts=[p for p in parts if isinstance(p,dict)]
    return bool(isinstance(parts,list) and parts and any(p.get('type') in ('image','record','video') for p in parts)
                and not any(p.get('type') in ('text','markdown','json') for p in parts))


def kernel_material(payload,content):
    parts=payload.get('message')
    if not isinstance(parts,list) or not parts or any(p.get('type')=='text' for p in parts if isinstance(p,dict)):
        return content,'external'
    cards=[p for p in parts if isinstance(p,dict) and p.get('type')=='json']
    if not cards:return content,'external'
    displayed=[]
    def visit(value):
        if isinstance(value,dict):
            for name,item in value.items():
                if name in ('prompt','title','desc','contentText','actTitle') and isinstance(item,str) and item.strip():
                    if item not in displayed:displayed.append(item)
                elif isinstance(item,(dict,list)):visit(item)
        elif isinstance(value,list):
            for item in value:visit(item)
    for card in cards:
        raw=card.get('data',{}).get('data')
        try:visit(json.loads(raw) if isinstance(raw,str) else raw)
        except (TypeError,ValueError):pass
    return 'QQ卡片引用材料：\n'+('\n'.join(displayed)[:1000] or '收到结构化卡片，尚无可提取的显示文本。'),'channel_notice'
