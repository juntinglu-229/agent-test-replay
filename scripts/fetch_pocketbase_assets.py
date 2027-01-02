"""Explicitly fetch the two pinned official archives. This never launches an executable."""
import argparse,io,json
from pathlib import Path
import urllib.request
from urllib.parse import urlsplit
import zipfile
from pocketbase_regression import PINS,sha,write

SIZES={'0.22.7':14709671,'0.22.8':14648391}
HOSTS={'github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'}
class OfficialRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        u=urlsplit(newurl)
        if u.scheme!='https' or u.hostname not in HOSTS or u.username or u.password:raise ValueError('unexpected release redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def get(url,limit):
    u=urlsplit(url)
    if u.scheme!='https' or u.hostname!='github.com' or not u.path.startswith('/pocketbase/pocketbase/releases/download/'):raise ValueError('not an approved official source')
    opener=urllib.request.build_opener(OfficialRedirect())
    with opener.open(urllib.request.Request(url,headers={'User-Agent':'Replay-PocketBase-regression-study'}),timeout=90) as response:
        data=response.read(limit+1)
        if response.status!=200 or len(data)>limit:raise ValueError('official asset size/status mismatch')
        return data

def unpack(version,archive,destination):
    if version not in PINS or sha(archive)!=PINS[version]['archive_sha256'] or len(archive)!=SIZES[version]:raise ValueError('archive fingerprint mismatch')
    dest=Path(destination)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        entries=z.infolist();names=[x.filename for x in entries]
        if set(names)!={'CHANGELOG.md','LICENSE.md','pocketbase.exe'} or len(names)!=3 or sum(x.file_size for x in entries)>50000000:raise ValueError('unexpected official zip structure')
        exe=z.read('pocketbase.exe')
        if sha(exe)!=PINS[version]['exe_sha256'] or exe[:2]!=b'MZ':raise ValueError('exe fingerprint mismatch')
        dest.mkdir(parents=True,exist_ok=False)
        for info in entries:(dest/info.filename).write_bytes(z.read(info))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',required=True,type=Path);a=p.parse_args();out=a.out.resolve();out.mkdir(parents=True,exist_ok=False);records=[]
    for version,pin in PINS.items():
        base=f'https://github.com/pocketbase/pocketbase/releases/download/v{version}/';name=f'pocketbase_{version}_windows_amd64.zip';checks=get(base+'checksums.txt',4096)
        entries={line.split()[1].lstrip('*'):line.split()[0] for line in checks.decode('ascii').splitlines() if len(line.split())==2}
        if entries.get(name)!=pin['archive_sha256']:raise ValueError('official checksum differs from pinned archive')
        archive=get(base+name,SIZES[version]);dest=out/version;unpack(version,archive,dest);(dest/'checksums.txt').write_bytes(checks);(dest/name).write_bytes(archive)
        records.append({'version':version,'upstream_commit':pin['commit'],'asset_url':base+name,'archive_sha256':sha(archive),'exe_sha256':sha((dest/'pocketbase.exe').read_bytes()),'bytes':len(archive)})
    write(out/'asset-verification.json',records);print('verified two official archives; no executables launched')
