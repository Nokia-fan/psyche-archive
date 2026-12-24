"""Operational contracts supplied by tools, independent of named activities.

A contract describes a possible effect, never an observed effect or a desire.
New adapters can register the same contract without changing kernel dispatch.
"""
import copy


DEFAULTS = [
    {'id':'file-content', 'tool':'read_file', 'kind':'file', 'operation':'observe',
     'predicate':'content', 'params':{'path':{'entity':'path'}}, 'result_field':'content', 'absence_field':'exists', 'cost':1.0},
    {'id':'file-content-range', 'tool':'file.read_range', 'kind':'file', 'operation':'observe',
     'predicate':'content', 'params':{'path':{'entity':'path'},'start_line':1,'end_line':100},
     'result_field':'content', 'cost':1.1},
    {'id':'file-line-count','tool':'file.measure','kind':'file','operation':'observe',
     'predicate':'line_count','params':{'path':{'entity':'path'}},'result_field':'line_count','cost':1.0},
    {'id':'file-complete-range','tool':'file.read_range','kind':'file','operation':'observe',
     'predicate':'content','requires':[{'predicate':'line_count','known':True}],
     'params':{'path':{'entity':'path'},'start_line':1,'end_line':{'observation':'line_count'}},
     'result_field':'content','cost':1.2},
    {'id':'file-change', 'tool':'write_file', 'kind':'file', 'operation':'change',
     'predicate':'content', 'params':{'path':{'entity':'path'},'content':{'choice':'value'}},
     'verify':'observe', 'invalidates':['content','line_count'], 'cost':1.0},
    {'id':'web-content', 'tool':'web_fetch', 'kind':'web', 'operation':'observe',
     'predicate':'content', 'params':{'url':{'entity':'reader_url','fallback':'url'}},
     'result_field':'body', 'cost':1.0},
    {'id':'http-content', 'tool':'http.fetch', 'kind':'web', 'operation':'observe',
     'predicate':'content', 'params':{'url':{'entity':'reader_url','fallback':'url'},'max_bytes':65536},
     'result_field':'body', 'cost':1.1},
]


def contracts(tools):
    result=copy.deepcopy(DEFAULTS)
    result.extend(copy.deepcopy(getattr(tools,'kernel_affordances',[])))
    return result


def bind(value,entity,choice,observations=None):
    if isinstance(value,dict):
        if 'entity' in value:
            result=entity.get(value['entity']) or entity.get(value.get('fallback'))
            if result is None:raise KeyError(value['entity'])
            return result
        if 'choice' in value:return choice[value['choice']]
        if 'observation' in value:
            item=(observations or {}).get(choice['subject']+'::'+value['observation'])
            if not item or not item.get('complete'):raise KeyError(value['observation'])
            return item['value']
        return {k:bind(v,entity,choice,observations) for k,v in value.items()}
    if isinstance(value,list):return [bind(v,entity,choice,observations) for v in value]
    return value
