"""Local, attributed photo catalog. No network fetch and no listing-specific claims."""
from pathlib import Path
import base64,json,uuid,os,hashlib
from urllib.parse import urlsplit
from risk_assessment import CATEGORIES

def catalog(root):
    root=Path(root); data=json.loads((root/'static/gallery_sources.json').read_text(encoding='utf-8'))
    extra=root/'static/reference_photos/user_sources.json'
    if extra.is_file():
        for category,refs in json.loads(extra.read_text(encoding='utf-8')).items():
            if category in data:data[category].extend(refs)
    for group in data.values():
        for r in group:
            p=root/r['local'].lstrip('/')
            if p.is_file():
                r['fingerprint']=hashlib.sha256(p.read_bytes()).hexdigest()
    return data

def cached(root):
    return list(dict.fromkeys(r['local'] for group in catalog(root).values() for r in group if (Path(root)/r['local'].lstrip('/')).is_file()))

def import_photo(root,d):
    if not isinstance(d,dict) or d.get('authorized') is not True:raise ValueError('Confirm the photo is authorized and is a category reference')
    category=d.get('category');root=Path(root)
    if category not in CATEGORIES:raise ValueError('Invalid category')
    content=base64.b64decode(d['content'],validate=True)
    if not 0<len(content)<=5*1024*1024:raise ValueError('Use an image up to 5 MB')
    suffix='.jpg' if content.startswith(b'\xff\xd8\xff') and content.endswith(b'\xff\xd9') else '.png' if content.startswith(b'\x89PNG\r\n\x1a\n') and content.endswith(b'IEND\xaeB`\x82') else ''
    if not suffix:raise ValueError('Use a genuine JPEG or PNG file')
    refs=catalog(root);requested=d.get('local');custom=not requested
    fingerprint=hashlib.sha256(content).hexdigest()
    if any(r.get('fingerprint')==fingerprint and r['local']!=requested for group in refs.values() for r in group):raise ValueError('This exact photograph is already in the reference library; choose a different photograph')
    if requested:
        r=next((r for r in refs[category] if r['local']==requested),None)
        if not r:raise ValueError('Unknown reference photograph')
        if Path(requested).suffix.lower()!=suffix:raise ValueError('The selected reference needs '+Path(requested).suffix+' format')
        # Explicit user confirmation that the image matches the credited source.
    else:
        name=str(d.get('name','')).strip()[:120];author=str(d.get('author','')).strip()[:120];license=str(d.get('license','')).strip()[:120];source=str(d.get('source','')).strip()[:400]
        if not name or not author or not license:raise ValueError('Title, photographer and permission/license are required')
        if source and (urlsplit(source).scheme not in ('http','https') or not urlsplit(source).netloc):raise ValueError('Source must be an HTTP(S) URL or blank for your own photo')
        source=source or '/static/reference_library.html'
        r=dict(name=name,author=author,license=license,source=source,licenseUrl=source,local='/static/reference_photos/local-'+uuid.uuid4().hex+suffix,url='',original='')
    dest=root/r['local'].lstrip('/');dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=dest.with_name(dest.name+'.tmp');tmp.write_bytes(content);os.replace(tmp,dest)
    if custom:
        manifest=dest.parent/'user_sources.json';existing=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
        existing.setdefault(category,[]).append(r)
        tmp=manifest.with_suffix('.tmp');tmp.write_text(json.dumps(existing,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(tmp,manifest)
    return r
