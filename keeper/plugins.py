"""Built-in, read-only reports. Only primitive facts cross into each report."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Plugin:
    title: str
    description: str
    options: dict
    project: object
    report: object


def profile_report(facts, option):
    note, mail, grouped = facts
    missing = [label for key, label, present in (
        ('note','手机号备注',note), ('mail','邮箱',mail), ('group','分组',grouped))
        if not present and option in (key, 'all')]
    return '缺少' + '、'.join(missing) if missing else ''


def device_report(facts, option):
    status, count = facts
    if status != 'ok':
        return '登录已失效' if status == 'expired' else '设备数量待核实'
    if count == 1:
        return '仅剩本机登录'
    return f'已登录 {count} 台，建议核对' if count > int(option) else ''


CATALOG = {
    'profile': Plugin('资料查漏', '检查备注、邮箱和分组是否已填写，仅使用填写状态。',
        {'all':'全部资料','note':'手机号备注','mail':'邮箱','group':'分组'},
        lambda a: (bool(a['phoneNote']), bool(a['email']), a['group'] != '未分组'), profile_report),
    'devices': Plugin('设备数量提醒', '检查最近一次检测结果，列出仅剩本机、数量待核实或超过上限的账号。',
        {str(n):f'上限 {n} 台' for n in (3, 5, 8, 10)},
        lambda a: (a['status'],len(a['devices'])), device_report)
}


def catalog(state):
    installed=state.get('plugins',{})
    result=[]
    for key,plugin in CATALOG.items():
        config=installed.get(key,{})
        result.append(dict(key=key,title=plugin.title,description=plugin.description,
            options=list(plugin.options.items()),installed=key in installed,
            enabled=config.get('enabled',False),option=config.get('option',next(iter(plugin.options))),
            scope=[i for i,a in enumerate(state['accounts']) if a['status']!='signedOut' and a['uid'] in config.get('uids',[])],
            log=config.get('log',[])))
    return result


def manage(state,p,timestamp):
    key=p.get('key')
    action=p.get('action')
    if key not in CATALOG:
        raise ValueError('找不到该内置插件。')
    plugin=CATALOG[key]
    installed=state.setdefault('plugins',{})
    if action=='install' and key not in installed:
        installed[key]=dict(enabled=False,uids=[],option=next(iter(plugin.options)),log=[])
        return
    if key not in installed:
        raise ValueError('请先安装插件。')
    config=installed[key]
    accounts=state['accounts']
    if action=='remove':
        del installed[key]
    elif action in ('enable','disable'):
        config['enabled']=action=='enable'
    elif action=='configure':
        scope=p.get('scope')
        if (not isinstance(scope,list) or len(scope)>len(accounts) or
            any(type(i) is not int or not 0<=i<len(accounts) or accounts[i]['status']=='signedOut' for i in scope) or
            len(set(scope))!=len(scope) or p.get('option') not in plugin.options):
            raise ValueError('请核对插件设置与账号范围。')
        config.update(uids=[accounts[i]['uid'] for i in scope],option=p['option'])
    elif action=='run':
        if not config['enabled']:
            raise ValueError('请先启用插件。')
        findings=[]
        total=0
        for i,a in enumerate(accounts):
            if a['status']=='signedOut' or a['uid'] not in config['uids']:
                continue
            total+=1
            reason=plugin.report(plugin.project(a),config['option'])
            if reason:
                findings.append(dict(id=i,reason=reason))
        if not total:
            raise ValueError('请先选择允许检查的账号。')
        config['log']=[dict(time=timestamp,total=total,hits=len(findings))]+config['log'][:9]
        return dict(total=total,findings=findings)
    else:
        raise ValueError('插件操作无效。')
