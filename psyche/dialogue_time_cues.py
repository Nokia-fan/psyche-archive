"""Translate standalone, explicit conversational waiting cues into clock inputs."""
import re


_NUMBER = r'(?:[0-9]{1,4}|半|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])'
_DURATION = rf'(?P<count>{_NUMBER})(?:个)?(?P<unit>小时|分钟|秒钟|秒)'
_RETURN = r'(?:回来(?:找你|再聊)?|再(?:联系你|聊)|回你(?:消息)?)'
_TIMED = (
    re.compile(rf'(?:请)?(?:你)?(?:先)?等我{_DURATION}(?:[，,](?:我)?(?:就|会)?{_RETURN})?'),
    re.compile(rf'(?:等我[，,])?我(?:过|再过)?{_DURATION}(?:以后|之后|后)?(?:就|会)?{_RETURN}'),
)
_DIGITS = dict(zip('一二两三四五六七八九', (1, 2, 2, 3, 4, 5, 6, 7, 8, 9)))
_QUIET = frozenset(('我想先安静一下', '我想先安静一会儿', '我希望先保持安静',
                    '我现在不想聊', '请先别联系我', '我想一个人待一会儿'))
_RETURNED = frozenset(('我回来了', '回来啦', '我回来啦', '我回来了呀'))


def companionship_cue(text, cue):
    line = text.strip().rstrip('。！!').replace(' ', '')
    if line in _QUIET:
        return 'quiet'
    if line in _RETURNED:
        return 'returned'
    return cue


def contact_cue(text):
    line = text.strip().rstrip('。！!').replace(' ', '')
    if line in ('不用等我了', '别等我了', '你不用等我了'):
        return 'cancel', None
    if line in ('等我一下', '等我一会儿', '等我一会', '我一会儿回来', '我待会儿回来'):
        return 'expected_contact', None
    for pattern in _TIMED:
        match = pattern.fullmatch(line)
        if match:
            count = match['count']
            if count.isdecimal():
                value = int(count)
            elif '十' in count:
                tens, ones = count.split('十')
                value = 10 * _DIGITS.get(tens, 1) + _DIGITS.get(ones, 0)
            else:
                value = .5 if count == '半' else _DIGITS[count]
            seconds = value * {'小时': 3600, '分钟': 60, '秒钟': 1, '秒': 1}[match['unit']]
            if seconds > 0:
                return 'expected_contact', seconds
    return None, None
