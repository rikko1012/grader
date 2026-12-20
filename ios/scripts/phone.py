"""Choose distinct conventional portrait iPhones in installed iOS runtimes."""
import json,re,sys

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
        if v[0]<27 or v>version:continue
        for phone in devices:
            if phone['name'] not in names or not phone.get('isAvailable',True):continue
            candidates.append((v==version,v,-names.index(phone['name']),phone['name'],phone['udid']))
    if not candidates:raise RuntimeError('No '+screen+' iPhone simulator available with iOS 27 or later')
    _,runtime,_,name,udid=max(candidates)
    print('Testing',name,'iOS','.'.join(map(str,runtime)),file=sys.stderr)
    return udid

if __name__=='__main__':
    print(choose(json.load(sys.stdin),sys.argv[1],sys.argv[2]))
