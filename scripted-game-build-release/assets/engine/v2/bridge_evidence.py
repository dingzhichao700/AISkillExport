"""Read shipped WebGL M2N/type registries inside the existing capability check."""
import hashlib
import json
import re
import struct
from pathlib import Path
from contracts import identity

SIG=re.compile(r'(?:v|i[1248]?|u[1248]?|r[48]|s\d+|typedbyref)+\Z')

def scoped_delegate_support(certificate,requirements,compiled_hashes,identity_binding,m2n):
    """Consume an audited closed creation/invocation graph, never a generic name rule."""
    if certificate.get('schema')!=1 or certificate.get('identity')!=identity_binding:return []
    if set(compiled_hashes)!=set(certificate['assemblies']) or any(compiled_hashes.get(name)!=digest for name,digest in certificate['assemblies'].items()):return []
    key=certificate['requirement'];closed=certificate['closedDelegate']
    calls=sorted(row for row in requirements if row.startswith('generic-callsite:'+key+'\t'))
    constructions=sorted(row for row in requirements if row.startswith('delegate-construction-site:'+closed+'\t'))
    if not calls or calls!=sorted(certificate['callsiteRows']) or not constructions or constructions!=sorted(certificate['constructionRows']):return []
    if not all(signature in m2n for signature in certificate['requiredM2n']):return []
    return [key]

def leb(buf,p,signed=False):
    value=shift=0
    while True:
        byte=buf[p];p+=1;value|=(byte&127)<<shift;shift+=7
        if shift>70:raise ValueError('Invalid WASM integer')
        if not byte&128:break
    if signed and byte&64:value-=1<<shift
    return value,p

def registries(blob,symbols):
    """Decode candidates only; caller must authenticate their runtime identity."""
    if blob[:8]!=b'\0asm\x01\0\0\0':raise ValueError('Unsupported WASM image')
    sections={};p=8
    while p<len(blob):
        sid=blob[p];size,p=leb(blob,p+1);sections[sid]=blob[p:p+size];p+=size
    def expr(buf,p):
        if buf[p]!=0x41:raise ValueError('Unknown WASM offset')
        value,p=leb(buf,p+1,True)
        if buf[p]!=0x0b or value<0:raise ValueError('Invalid WASM offset')
        return value,p+1
    segments=[];buf=sections[11];n,p=leb(buf,0)
    for _ in range(n):
        flags,p=leb(buf,p)
        if flags==2:
            memory,p=leb(buf,p)
            if memory:raise ValueError('Unsupported WASM memory')
        elif flags!=0:raise ValueError('Unsupported passive WASM data')
        offset,p=expr(buf,p);size,p=leb(buf,p);segments.append((offset,buf[p:p+size]));p+=size
    end=max(off+len(data) for off,data in segments)
    if end>128*1024*1024:raise ValueError('WASM data exceeds supported range')
    image=bytearray(end)
    for off,data in segments:image[off:off+len(data)]=data
    table={};buf=sections[9];n,p=leb(buf,0)
    for _ in range(n):
        flags,p=leb(buf,p)
        if flags==2:
            tid,p=leb(buf,p)
            if tid:raise ValueError('Unsupported WASM table')
        elif flags!=0:raise ValueError('Unsupported WASM element segment')
        offset,p=expr(buf,p)
        if flags==2:
            if buf[p]!=0:raise ValueError('Unsupported WASM element kind')
            p+=1
        count,p=leb(buf,p)
        for i in range(count):fn,p=leb(buf,p);table[offset+i]=fn
    strings={}
    def text(at):
        if at not in strings:
            if not 0<at<len(image):raise ValueError('Invalid registry string pointer')
            stop=image.find(0,at,min(at+2048,len(image)))
            if stop<0:raise ValueError('Unterminated registry string')
            strings[at]=bytes(image[at:stop]).decode('utf-8')
        return strings[at]
    def pair(at):return struct.unpack_from('<II',image,at)
    def m2n(at):
        ptr,slot=pair(at);name=text(ptr)
        if not SIG.fullmatch(name) or not symbols.get(str(table.get(slot)),'').startswith('__M2N_'):raise ValueError('Not M2N')
        return name,slot
    def value_type(at):
        ptr,sig=pair(at);name=text(ptr);code=text(sig)
        if not re.fullmatch(r'[\w.`:<>,+/ \[\]&-]+',name) or not re.fullmatch(r's\d+',code):raise ValueError('Not a value-type registry')
        return name,code
    def unique_table(reader):
        # Tables are complete, contiguous pairs ending with {0,0}; interior hits
        # and arbitrary signature strings are not accepted as independent proof.
        candidates=[];at=0
        while at+8<=len(image):
            start=at;rows=[]
            try:
                while at+8<=len(image):
                    if pair(at)==(0,0):break
                    rows.append(reader(at));at+=8
                if len(rows)>=2 and pair(at)==(0,0) and len(dict(rows))==len(rows):candidates.append((start,dict(rows)))
            except (ValueError,UnicodeError,IndexError,struct.error):pass
            at=max(start+4,at+4)
        if len(candidates)!=1:raise ValueError('Registry not uniquely established')
        return candidates[0]
    address,calls=unique_table(m2n);type_address,types=unique_table(value_type)
    return {'m2n':set(calls),'types':types,'registryAddress':address,'typeRegistryAddress':type_address,'entries':len(calls)}

def from_record(record,requirements,compiled=None):
    """No mutable project source or unverified signature-name allowlists."""
    try:
        anchor_path=Path(__file__).parent/'cache/bridge-evidence'/(record['baseVersion']+'.json')
        anchor=json.loads(anchor_path.read_text(encoding='utf-8-sig'))
        if anchor.get('schema')!=1 or anchor.get('baseVersion')!=record['baseVersion'] or anchor.get('direction')!='M2N' or anchor.get('abi')!='hybridclr-webgl-wasm32':raise ValueError('Unsupported bridge evidence identity')
        mini=Path(record['minigameDirectory']);origin=mini.parents[2]
        original=json.loads((origin/'cache-record.json').read_text(encoding='utf-8-sig'))
        if original.get('metadataChecksum')!=identity({k:v for k,v in original.items() if k!='metadataChecksum'}):raise ValueError('Original base record checksum differs')
        if original['baseVersion']!=record['baseVersion'] or original['minigameDirectory']!=str(mini):raise ValueError('Original base identity differs')
        if record['metadata']!=original['metadata'] or record['artifacts'][record['metadata']]!=original['artifacts'][original['metadata']]:raise ValueError('AOT metadata identity differs')
        wasm=Path(original['uploadRoot'])/'Build/webgl.wasm'
        symbols=mini/'webgl.wasm.symbols.unityweb'
        def verified(path,entry):
            data=path.read_bytes()
            if hashlib.sha256(data).hexdigest()!=entry['sha256']:raise ValueError('Bridge artifact changed: '+str(path))
            return data
        blob=verified(wasm,original['artifacts'][original['uploadRoot']]['Build/webgl.wasm'])
        symbol_data=verified(symbols,record['artifacts'][str(mini)]['webgl.wasm.symbols.unityweb'])
        if hashlib.sha256(blob).hexdigest()!=anchor['wasmSha256'] or hashlib.sha256(symbol_data).hexdigest()!=anchor['symbolsSha256']:raise ValueError('Bridge evidence belongs to another artifact')
        names=json.loads(symbol_data)
        proof=registries(blob,names)
        observed={'registryAddress':proof['registryAddress'],'typeRegistryAddress':proof['typeRegistryAddress'],
                  'entries':proof['entries'],'m2nKeysSha256':identity(sorted(proof['m2n'])),'valueTypesSha256':identity(proof['types'])}
        if observed!=anchor['registries']:raise ValueError('Runtime registration anchor differs')
    except (OSError,KeyError,ValueError,IndexError,struct.error,UnicodeError) as error:
        return {'supported':[],'rejected':[],'status':'unavailable','reason':str(error)}
    grouped={}
    for row in requirements:
        if not row.startswith('m2n-call:'):continue
        key,tokens=row[len('m2n-call:'):].split('\t',1)
        parts=[]
        for token in tokens.split('|'):
            if token.startswith('value:'):token=proof['types'].get(token[6:],'?')
            parts.append(token)
        grouped.setdefault(key,[]).append(None if '?' in parts else ''.join(parts))
    supported=[];rejected=[]
    for key,signatures in grouped.items():
        if all(sig is not None and sig in proof['m2n'] for sig in signatures):supported.append(key)
        elif all(sig is not None for sig in signatures):rejected.append(key)
    scoped={'status':'not-used'}
    registration=anchor.get('delegateExecution')
    if registration and compiled is not None:
        try:
            name=registration['file']
            if Path(name).name!=name:raise ValueError('Invalid delegate certificate path')
            certificate_path=anchor_path.parent/name;data=certificate_path.read_bytes()
            if hashlib.sha256(data).hexdigest()!=registration['sha256']:raise ValueError('Delegate certificate hash differs')
            certificate=json.loads(data)
            runtime_root=origin/'runtime/merged/libil2cpp'
            historical=json.loads((origin/'result.json').read_text(encoding='utf-8-sig'))['stages']['runtime']['artifacts']['runtime/merged/libil2cpp']
            for relative,digest in certificate['runtimeSources'].items():
                if not relative.startswith('hybridclr/') or '..' in Path(relative).parts:raise ValueError('Invalid delegate runtime source')
                if historical[relative]['sha256']!=digest or hashlib.sha256((runtime_root/relative).read_bytes()).hexdigest()!=digest:
                    raise ValueError('Delegate runtime source differs')
            metadata=Path(record['metadata'])/'compiler/mscorlib.dll';metadata_sha=hashlib.sha256(metadata.read_bytes()).hexdigest()
            if original['artifacts'][record['metadata']]['compiler/mscorlib.dll']['sha256']!=metadata_sha:raise ValueError('Delegate metadata differs')
            binding={'baseVersion':record['baseVersion'],'wasmSha256':anchor['wasmSha256'],
                     'runtimeCommit':record['toolIdentity']['runtimePins']['hybridclr']['commit'],'mscorlibSha256':metadata_sha}
            hashes={path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in Path(compiled).glob('*.dll')}
            supported.extend(scoped_delegate_support(certificate,requirements,hashes,binding,proof['m2n']))
            scoped={'status':'verified-scoped-static-path' if certificate['requirement'] in supported else 'unproven',
                    'certificateSha256':registration['sha256']}
        except (OSError,KeyError,ValueError,TypeError) as error:
            scoped={'status':'unavailable','reason':str(error)}
    return {'supported':sorted(supported),'rejected':sorted(rejected),'status':'verified-shipped-wasm',
            'baseVersion':record['baseVersion'],'abi':anchor['abi'],'direction':anchor['direction'],
            'registrationEvidenceSha256':hashlib.sha256(anchor_path.read_bytes()).hexdigest(),
            'wasmSha256':hashlib.sha256(blob).hexdigest(),'entries':proof['entries'],
            'registryAddress':proof['registryAddress'],'typeRegistryAddress':proof['typeRegistryAddress'],
            'scopedDelegateEvidence':scoped}
