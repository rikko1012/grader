"""Choose distinct conventional portrait iPhones in installed iOS runtimes."""
import json,os,re,sys
FLOOR=int(os.environ.get('PG_SDK_FLOOR','27'))

def choose(data,screen,sdk):
    names={
        'large':('iPhone 18 Pro Max','iPhone 17 Pro Max','iPhone 16 Pro Max'),
        'small':('iPhone 17e','iPhone 16e','iPhone SE (3rd generation)','iPhone 17','iPhone 16')
    }[screen]
    version=tuple(int(n) for n in sdk.split('.')[:2])
    candidates=[]
    for runtime,devices in data['devices'].items():
        match=re.search(r'\.iOS-(\d+)-(\d+)(?:-\d+)?$',runtime)
        if not match:continue
        v=tuple(map(int,match.groups()))
        if v[0]<FLOOR or v>version:continue
        for phone in devices:
            if phone['name'] not in names or not phone.get('isAvailable',True):continue
            candidates.append((v==version,v,-names.index(phone['name']),phone['name'],phone['udid']))
    if not candidates:raise RuntimeError('No '+screen+' iPhone simulator available with iOS '+str(FLOOR)+' or later')
    _,runtime,_,name,udid=max(candidates)
    print('Testing',name,'iOS','.'.join(map(str,runtime)),file=sys.stderr)
    return udid

def smallest(data,sdk):
    """The shortest screen the app still runs on, as (device type, runtime) for simctl create. None if this Xcode has none."""
    version=tuple(int(n) for n in sdk.split('.')[:2])
    for name in ('iPhone SE (3rd generation)','iPhone 13 mini'):
        for runtime in sorted(data['runtimes'],key=lambda r:[int(n) for n in r['version'].split('.')],reverse=True):
            v=tuple(int(n) for n in runtime['version'].split('.')[:2])
            if runtime.get('platform')!='iOS' or not runtime.get('isAvailable',True) or v>version or v<(17,4):continue
            for kind in runtime.get('supportedDeviceTypes',[]):
                if kind['name']==name:
                    print('Smallest screen',name,'iOS',runtime['version'],file=sys.stderr)
                    return kind['identifier']+' '+runtime['identifier']
    return ''

def version(data,wanted):
    """An iPhone for one iOS version, as (device type, runtime, runtime build) for simctl create. Empty if that version is not installed."""
    # The first supported device can have two displays. Prefer a single
    # portrait display, with a deterministic fallback across Xcode versions.
    phones=('iPhone 17','iPhone 16','iPhone 15','iPhone 18 Pro','iPhone 17 Pro',
            'iPhone 18 Pro Max','iPhone 17 Pro Max','iPhone 17e','iPhone 16e')
    def priority(kind):
        name=kind['name']
        return (name.startswith('iPhone Duo'),phones.index(name) if name in phones else len(phones),name)
    for runtime in data['runtimes']:
        if runtime.get('platform')!='iOS' or not runtime.get('isAvailable',True):continue
        if runtime['version'].split('.')[:2]!=wanted.split('.')[:2]:continue
        kinds=[k for k in runtime.get('supportedDeviceTypes',[]) if k['name'].startswith('iPhone')]
        if not kinds:continue
        kind=min(kinds,key=priority)
        print('Testing',kind['name'],'iOS',runtime['version'],runtime['buildversion'],file=sys.stderr)
        return ' '.join((kind['identifier'],runtime['identifier'],runtime['buildversion']))
    return ''

if __name__=='__main__':
    data=json.load(sys.stdin)
    if sys.argv[1]=='version':print(version(data,sys.argv[2]));sys.exit()
    print(smallest(data,sys.argv[2]) if sys.argv[1]=='smallest' else choose(data,sys.argv[1],sys.argv[2]))
