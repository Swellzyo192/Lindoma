"""Opt-in Piper sources and local imports; no code/plugins, no automatic fetches."""
from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from typing import NotRequired, TypedDict, cast

from .model_transport import CancelCheck, ProgressCallback


class Artifact(TypedDict):
    url: str
    bytes: int
    sha256: NotRequired[str]
    git_blob: NotRequired[str]


class CatalogVoice(TypedDict):
    id: str
    name: str
    language: str
    origin: str
    model: Artifact
    config: Artifact


class InstalledVoice(TypedDict):
    id: str
    name: str
    language: str
    origin: str
    model_hash: str
    config_hash: str
    model_size: int
    config_size: int


class VoiceRecord(TypedDict):
    id: str
    name: str
    language: str
    origin: str
    model: NotRequired[Artifact]
    config: NotRequired[Artifact]
    model_hash: NotRequired[str]
    config_hash: NotRequired[str]
    model_size: NotRequired[int]
    config_size: NotRequired[int]


class CatalogState(TypedDict, total=False):
    sources: dict[str, list[CatalogVoice]]
    installed: dict[str, InstalledVoice]

import hashlib
import io
import json
import os
import re
import stat
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

from .community_transport import transfer, url_parts
from .model_transport import checked_cache_path, PIPER_ORIGINS
from .settings_store import read_settings, update_settings
from .standalone_onnx import validate as validate_onnx

MIB = 1024**2
MODEL_MAX, CONFIG_MAX = 500*MIB, MIB
SOURCE_MAX = 3*MIB
MAX_VOICES, MAX_SOURCES = 2000, 16
TAG = "lindoma.piper-catalog.v1"
_HASH = re.compile(r"[a-f0-9]{64}")
_GIT = re.compile(r"[a-f0-9]{40}")
_HF_REPO = re.compile(r"/([A-Za-z0-9][A-Za-z0-9._-]{0,80}/[A-Za-z0-9][A-Za-z0-9._-]{0,80})/?")
_LANGUAGE = re.compile(r"[A-Za-z]{2,3}(?:[-_][A-Za-z]{2,4})?")
CUSTOM = re.compile(r"userpiper-[a-f0-9]{40}")


def directory(cache_dir: Path | str | None=None) -> Path:
    if cache_dir is None:
        from lindoma.user_paths import current
        cache_dir = current().piper_cache_dir
    return Path(cache_dir)


def _state_path(root: Path | str | None) -> Path:
    return checked_cache_path(directory(root), "community-voices.json")


def _shape(st: dict[str, object]) -> CatalogState:
    sources, installed = st.get('sources', {}), st.get('installed', {})
    if (not isinstance(sources, dict) or not isinstance(installed, dict)
            or len(sources)>MAX_SOURCES or len(installed)>MAX_VOICES):
        raise ValueError("Повреждён файл пользовательских каталогов.")
    count=0
    for url, rows in sources.items():
        p = url_parts(url)
        if not isinstance(rows, list) or len(rows) > MAX_VOICES:
            raise ValueError("Неверный список голосов в сохранённом каталоге.")
        hf=p.hostname=='huggingface.co' and _HF_REPO.fullmatch(p.path) is not None
        count+=len(rows)
        if count>MAX_VOICES: raise ValueError('Слишком много сохранённых записей.')
        for row in rows:
            parsed = _row(row,url,hf=hf)
            if parsed['id'] != row.get('id') or parsed['origin'] != row.get('origin'):
                raise ValueError("Неверная запись каталога.")
    for vid,e in installed.items():
        if (not CUSTOM.fullmatch(vid) or not isinstance(e, dict) or e.get('id')!=vid
                or not all(isinstance(e.get(k),str) and _HASH.fullmatch(e[k]) for k in ('model_hash','config_hash'))
                or not all(type(e.get(k)) is int and 0<e[k]<=lim for k,lim in [('model_size',MODEL_MAX),('config_size',CONFIG_MAX)])):
            raise ValueError("Неверная запись установленного голоса.")
        _text(e.get('name')); _text(e.get('origin'),253); _text(e.get('language'),16)
    return cast(CatalogState, st)


def snapshot(root: Path | str | None) -> CatalogState:
    try:
        path = _state_path(root)
        if not path.exists(): return {}
        info = path.stat()
        if info.st_size > 16*MIB: return {}
        return _cached_snapshot(path,info.st_size,info.st_mtime_ns,info.st_ctime_ns,info.st_ino)
    except (OSError,ValueError,TypeError,AttributeError,RecursionError):
        return {}


from functools import lru_cache
@lru_cache(maxsize=4)
def _cached_snapshot(path: Path,size: int,mtime: int,ctime: int,ino: int) -> CatalogState:
    # All callers treat the cached snapshot as read-only.
    return _shape(read_settings(path))


def _update(root: Path | str | None, edit: Callable[[CatalogState], None], *,
            rollback: Callable[[], None] | None = None) -> None:
    path=_state_path(root)
    if path.exists() and path.stat().st_size>16*MIB: raise ValueError("Файл каталога слишком велик.")
    def guarded(st: dict[str, object]) -> None:
        edit(_shape(st))
        if len(json.dumps(st,ensure_ascii=False,indent=2).encode())>16*MIB:
            raise ValueError("Слишком большой каталог.")
    update_settings(path, guarded, rollback=rollback)


def _text(value: object, limit: int=96) -> str:
    if not isinstance(value, str) or not value.strip() or len(value)>limit or not all(c.isprintable() for c in value):
        raise ValueError("Недопустимый текст в каталоге.")
    return value.strip()


def _language(value: object) -> str:
    return value.lower() if isinstance(value,str) and _LANGUAGE.fullmatch(value) else "und"


def _id(model_hash: str, config_hash: str) -> str:
    return 'userpiper-'+hashlib.sha256((model_hash+':'+config_hash).encode('ascii')).hexdigest()[:40]


def _artifact(obj: object, base: str, suffix: str, cap: int, *, git: bool=False) -> Artifact:
    if not isinstance(obj,dict): raise ValueError("В записи нет файла модели/конфигурации.")
    url=urljoin(base,_text(obj.get('url'),2048))
    p=url_parts(url)
    if p.hostname!=url_parts(base).hostname or not p.path.lower().endswith(suffix):
        raise ValueError("Файлы должны находиться на сайте каталога и иметь ожидаемое расширение.")
    size=obj.get('bytes')
    if type(size) is not int or not 1<=size<=cap:
        raise ValueError("Некорректный размер файла.")
    digest=obj.get('sha256','')
    if isinstance(digest,str) and _HASH.fullmatch(digest):
        return {'url':url,'bytes':size,'sha256':digest}
    blob=obj.get('git_blob','')
    if git and isinstance(blob,str) and _GIT.fullmatch(blob):
        return {'url':url,'bytes':size,'git_blob':blob}
    raise ValueError("Для каждого файла нужен SHA-256.")


def _row(obj: object, base: str, *, hf: bool=False) -> CatalogVoice:
    if not isinstance(obj,dict):
        raise ValueError("Некорректная запись каталога.")
    mo=_artifact(obj.get('model'),base,'.onnx',MODEL_MAX)
    co=_artifact(obj.get('config'),base,'.onnx.json',CONFIG_MAX,git=hf)
    return {"id": _id(mo["sha256"], co.get("sha256") or co["git_blob"]),
            "name": _text(obj.get("name")), "language": _language(obj.get("language")),
            "model": mo, "config": co, "origin": cast(str, url_parts(base).hostname)}


class _Discovery(HTMLParser):
    href: str | None = None
    def handle_starttag(self,tag: str,attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag=='link' and 'lindoma-voices' in (attributes.get('rel') or '').lower().split():
            self.href=attributes.get('href')


def _document(url: str, hosts: Collection[str | None],check: CancelCheck, *, allow_query: bool=False) -> tuple[bytes, str]:
    out=io.BytesIO()
    final=transfer(url,out.write,limit=SOURCE_MAX,hosts=hosts,check=check,allow_query=allow_query)
    return out.getvalue(),final


def _hf_rows(repo: str, doc: object) -> list[CatalogVoice]:
    if not isinstance(doc,dict) or not _GIT.fullmatch(str(doc.get('sha',''))) or not isinstance(doc.get('siblings'),list):
        raise ValueError("Hugging Face не вернул метаданные ревизии.")
    files={f['rfilename']:f for f in doc['siblings'] if isinstance(f,dict) and isinstance(f.get('rfilename'),str)}
    base='https://huggingface.co/'+repo+'/resolve/'+doc['sha']+'/'
    rows: list[CatalogVoice] = []
    for path, model in files.items():
        if not path.endswith('.onnx') or path+'.json' not in files: continue
        if not all(re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9._-]{0,120}',s) for s in path.split('/')): continue
        cfg=files[path+'.json']
        def asset(f: dict[str, object],p: str) -> dict[str, object]:
            lfs=f.get('lfs') or {}
            if not isinstance(lfs,dict): lfs={}
            return {'url':base+p,'bytes':f.get('size'), 'sha256':lfs.get('sha256',''), 'git_blob':f.get('blobId','')}
        name=path.rsplit('/',1)[-1][:-5]
        try:
            rows.append(_row(dict(name=name,language=name.split('-')[0],
                                  model=asset(model,path),config=asset(cfg,path+'.json')),base,hf=True))
        except ValueError:
            continue
        if len(rows)>MAX_VOICES: raise ValueError("Слишком много голосов в каталоге.")
    return rows


def fetch_source(url: str,check: CancelCheck=lambda: None) -> list[CatalogVoice]:
    p=url_parts(url)
    hf=_HF_REPO.fullmatch(p.path) if p.hostname=='huggingface.co' else None
    if hf:
        raw,_=_document("https://huggingface.co/api/models/"+hf[1]+"?blobs=true",{p.hostname},check,allow_query=True)
        rows=_hf_rows(hf[1],json.loads(raw))
    else:
        raw,base=_document(url,{p.hostname},check)
        if raw.lstrip().startswith(b'<'):
            parser=_Discovery()
            parser.feed(raw.decode('utf-8-sig'))
            if not parser.href: raise ValueError('Сайт не объявляет каталог: нужна ссылка JSON или репозиторий Piper на Hugging Face.')
            base=urljoin(base,parser.href)
            if url_parts(base).hostname!=p.hostname:
                raise ValueError("Манифест должен находиться на том же сайте.")
            raw,base=_document(base,{p.hostname},check)
        doc=json.loads(raw)
        if not isinstance(doc,dict) or doc.get('format')!=TAG or not isinstance(doc.get('voices'),list):
            raise ValueError("Неподдерживаемый каталог. Нужен формат "+TAG)
        if len(doc['voices'])>MAX_VOICES: raise ValueError("Слишком много голосов.")
        rows=[_row(v,base) for v in doc['voices']]
    unique={v['id']:v for v in rows}
    if not unique: raise ValueError("Не найдено автономных пар Piper .onnx + .onnx.json.")
    return list(unique.values())


def save_source(root: Path | str | None,url: str,rows: list[CatalogVoice]) -> None:
    def edit(state: CatalogState) -> None:
        sources=state.setdefault('sources',{})
        sources[url]=rows
        if len(sources)>MAX_SOURCES or sum(len(s) for s in sources.values())>MAX_VOICES:
            raise ValueError("Лимит: 16 источников и 2 000 голосов.")
        if len(json.dumps(state,ensure_ascii=False,indent=2).encode())>16*MIB:
            raise ValueError("Слишком большой каталог.")
    _update(root,edit)


def remove_source(root: Path | str | None,url: str) -> None:
    def edit(state: CatalogState) -> None:
        state.get('sources',{}).pop(url,None)
    _update(root,edit)


def records(root: Path | str | None, *, installed_only: bool=False) -> dict[str, VoiceRecord]:
    st=snapshot(root)
    rows: dict[str, VoiceRecord] = {}
    if not installed_only:
        for entries in st.get('sources',{}).values():
            for e in entries:
                if isinstance(e,dict) and CUSTOM.fullmatch(str(e.get('id',''))):
                    rows[e['id']]=cast(VoiceRecord, e)
    for vid,e in st.get('installed',{}).items():
        if isinstance(e,dict) and CUSTOM.fullmatch(vid):
            rows[vid]=cast(VoiceRecord, {**rows.get(vid,{}),**e})
    return rows


def installed_pin(root: Path | str | None, vid: str) -> tuple[int, str, int, str] | None:
    row=snapshot(root).get('installed',{}).get(vid)
    if not row:
        return None
    return (row['model_size'],row['model_hash'],row['config_size'],row['config_hash'])


def _copy_local(src: Path,dest: Path,cap: int,check: CancelCheck) -> tuple[int, str]:
    before=src.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=cap:
        raise ValueError("Ожидается обычный файл допустимого размера.")
    digest=hashlib.sha256()
    n=0
    fd=os.open(src,os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0))
    with os.fdopen(fd,'rb') as f,dest.open('xb') as out:
        actual=os.fstat(f.fileno())
        if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(before,actual):
            raise ValueError("Файл изменился во время импорта.")
        while chunk:=f.read(262144):
            check(); n+=len(chunk)
            if n>cap: raise ValueError("Файл слишком велик.")
            digest.update(chunk);out.write(chunk)
    return n,digest.hexdigest()


def _config(path: Path) -> str:
    doc=json.loads(path.read_bytes())
    if not isinstance(doc,dict) or not isinstance(doc.get('audio'),dict):
        raise ValueError("Не конфигурация Piper.")
    rate=doc['audio'].get('sample_rate')
    if type(rate) is not int or not 8000<=rate<=192000 or not isinstance(doc.get('phoneme_id_map'),dict) or not doc['phoneme_id_map']:
        raise ValueError("В конфигурации Piper нет sample_rate или phoneme_id_map.")
    kind=doc.get("phoneme_type","espeak")
    espeak=doc.get("espeak")
    if (kind not in ("espeak","text") or not isinstance(espeak,dict)
            or not isinstance(espeak.get("voice"),str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_+-]{0,40}",espeak["voice"])):
        raise ValueError("Поддерживаются только автономные Piper espeak/text без внешних словарей.")
    if any(type(doc.get(key)) is not int or not 1<=doc[key]<=65536 for key in ("num_symbols","num_speakers")):
        raise ValueError("Некорректная конфигурация Piper.")
    if any(not isinstance(ids,list) or not 1<=len(ids)<=128 or
           any(type(i) is not int or not 0<=i<doc["num_symbols"] for i in ids) for ids in doc["phoneme_id_map"].values()):
        raise ValueError("Некорректная карта фонем.")
    language=doc.get('language',{})
    return _language(language.get('code')) if isinstance(language,dict) else 'und'


def _publish(root: Path,model: Path,cfg: Path,*,vid: str | None,name: str,language: str,origin: str,check: CancelCheck) -> str:
    def digest(p: Path) -> str:
        with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
    a,b=digest(model),digest(cfg)
    language_cfg=_config(cfg)
    validate_onnx(model)
    check()
    voice_key = vid or _id(a, b)
    receipt: InstalledVoice = {"id": voice_key, "name": _text(name),
        "language": language_cfg if language == "und" else language, "origin": origin,
        "model_hash": a, "config_hash": b, "model_size": model.stat().st_size,
        "config_size": cfg.stat().st_size}
    created: list[Path] = []

    def rollback() -> None:
        for path in reversed(created):
            path.unlink(missing_ok=True)

    def edit(st: CatalogState) -> None:
        entries=st.setdefault('installed',{})
        if voice_key not in entries and len(entries)>=MAX_VOICES: raise ValueError("Лимит локальных голосов исчерпан.")
        dst=checked_cache_path(root,voice_key+'.onnx'); conf=checked_cache_path(root,voice_key+'.onnx.json')
        if dst.exists() or conf.exists():
            if not (dst.is_file() and conf.is_file() and digest(dst)==a and digest(conf)==b):
                raise ValueError("Другая или неполная пара уже существует; файлы не изменены.")
        else:
            cfg.rename(conf)
            created.append(conf)
            model.rename(dst)
            created.append(dst)
        entries[voice_key]=receipt
    _update(root, edit, rollback=rollback)
    return voice_key


def import_models(root: Path | str | None, models: Sequence[Path | str], check: CancelCheck=lambda:None) -> tuple[list[str], list[str]]:
    """Continue after per-file errors, reporting each result; limit each batch."""
    root=directory(root); root.mkdir(parents=True,exist_ok=True)
    if not 1<=len(models)<=32: raise ValueError("Выберите от 1 до 32 ONNX-файлов.")
    successes: list[str] = []; errors: list[str] = []
    _state_path(root)
    for original in dict.fromkeys(map(Path,models)):
        try:
            check()
            if original.suffix.lower()!='.onnx':
                raise ValueError("Нужен файл .onnx.")
            companion=original.with_name(original.name+'.json')
            if not companion.is_file():
                raise ValueError("Рядом нет "+original.name+".json")
            with tempfile.TemporaryDirectory(dir=root,prefix='.import-') as name:
                m=Path(name)/'model'; c=Path(name)/'config'
                _copy_local(companion,c,CONFIG_MAX,check)
                _copy_local(original,m,MODEL_MAX,check)
                successes.append(_publish(root,m,c,vid=None,name=original.stem,language='und',origin='local',check=check))
        except InterruptedError:
            errors.append("Остановлено пользователем. Уже добавленные пары сохранены.")
            break
        except (OSError,ValueError,RecursionError) as err:
            errors.append(f"{original.name}: {err}")
    return successes,errors



def import_rc4_pair(root: Path | str | None, source_root: Path | str, legacy_id: str, *, confirmed: bool=False, check: CancelCheck=lambda: None) -> str:
    """Explicit, offline migration of one installed RC4 Piper pair.

    Never add donor catalogs at startup, reuse unchecked files or enable an
    imported voice. Verify the donor's full receipt on staged files, then
    apply the existing standalone graph/config admission checks and publish
    under the content-derived local ID. The donor remains untouched.
    """
    if confirmed is not True:
        raise PermissionError("RC4 voice import requires explicit confirmation.")
    if type(legacy_id) is not str or not re.fullmatch(r"custom-[A-Za-z0-9_-][A-Za-z0-9._-]{0,59}-[0-9a-f]{10}", legacy_id):
        raise ValueError("Invalid RC4 voice identifier.")
    source = Path(source_root)
    root = directory(root)
    if getattr(source, "is_junction", lambda: False)() or getattr(root, "is_junction", lambda: False)():
        raise ValueError("Invalid community cache directory.")
    manifest = checked_cache_path(source, "community_voices.json")
    original_model = checked_cache_path(source, legacy_id + ".onnx")
    original_config = checked_cache_path(source, legacy_id + ".onnx.json")
    _state_path(root)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=".rc4-import-") as work:
        staged = Path(work)
        _copy_local(manifest, staged / "receipt.json", 16*MIB, check)
        try:
            document = json.loads((staged / "receipt.json").read_bytes())
        except (ValueError, RecursionError):
            raise ValueError("Invalid RC4 voice receipt.") from None
        rows = document.get("voices") if isinstance(document, dict) else None
        if type(rows) is not list or len(rows) > 1000:
            raise ValueError("Invalid RC4 voice receipt.")
        matches = []
        for record in rows:
            if type(record) is not dict:
                continue
            repo, path, commit = (record.get(k) for k in ("repository", "path", "commit"))
            digest, config_digest = (record.get(k) for k in ("model_sha256", "config_sha256"))
            size, config_size = (record.get(k) for k in ("model_size", "config_size"))
            if (not all(type(v) is str for v in (repo, path, commit, digest, config_digest))
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}", repo)
                or not re.fullmatch(r"(?:[A-Za-z0-9_-][A-Za-z0-9._-]{0,120}/){0,8}[A-Za-z0-9_-][A-Za-z0-9._-]{0,120}", path)
                or not path.endswith(".onnx") or not _GIT.fullmatch(commit)
                or not _HASH.fullmatch(digest) or not _HASH.fullmatch(config_digest)
                or type(size) is not int or not 1 <= size <= MODEL_MAX
                or type(config_size) is not int or not 1 <= config_size <= CONFIG_MAX):
                continue
            name = path.rsplit("/", 1)[-1].removesuffix(".onnx")
            suffix = hashlib.sha256(f"{repo}/{path}:{digest}".encode()).hexdigest()[:10]
            if f"custom-{name[:60]}-{suffix}" == legacy_id:
                matches.append((name, size, digest, config_size, config_digest))
        if len(matches) != 1:
            raise ValueError("RC4 installed pair must have exactly one complete receipt.")
        name, size, digest, config_size, config_digest = matches[0]
        if _copy_local(original_config, staged / "config", config_size, check) != (config_size, config_digest):
            raise ValueError("RC4 configuration fingerprint mismatch.")
        if _copy_local(original_model, staged / "model", size, check) != (size, digest):
            raise ValueError("RC4 model fingerprint mismatch.")
        return _publish(root, staged / "model", staged / "config", vid=None,
                        name=name[:96], language="und", origin="rc4-import", check=check)


def install_remote(root: Path | str | None,vid: str,*,check: CancelCheck=lambda:None,on_progress: ProgressCallback | None=None) -> str:
    root=directory(root); state=snapshot(root)
    match=next(((url,row) for url,rows in state.get('sources',{}).items()
                for row in rows if row.get('id')==vid),None)
    if not match: raise ValueError("Источник голоса больше не подключён.")
    url,row=match; p=url_parts(url)
    hf=p.hostname=='huggingface.co' and _HF_REPO.fullmatch(p.path) is not None
    row=_row(row,url,hf=hf)
    if row['id']!=vid: raise ValueError("Манифест изменился. Обновите каталог.")
    hosts=PIPER_ORIGINS if hf else {p.hostname}
    total=row['model']['bytes']+row['config']['bytes']; done=0
    with tempfile.TemporaryDirectory(dir=root,prefix='.external-') as name:
        for key, asset in (('config', row['config']), ('model', row['model'])):
            h=hashlib.sha256() if 'sha256' in asset else hashlib.sha1(b'blob '+str(asset['bytes']).encode()+b'\0',usedforsecurity=False)
            with (Path(name)/key).open('xb') as target:
                def write(data: bytes) -> None:
                    target.write(data); h.update(data)
                def progress(n: int) -> None:
                    if on_progress: on_progress(100*(done+n)/total,(done+n)/MIB,total/MIB)
                transfer(asset['url'],write,limit=asset['bytes'],expected=asset['bytes'],
                         hosts=hosts,check=check,progress=progress)
            if h.hexdigest()!=(asset.get('sha256') or asset['git_blob']):
                raise ValueError("Контрольная сумма файла не совпала.")
            done+=asset['bytes']
        return _publish(root,Path(name)/'model',Path(name)/'config',vid=vid,name=row['name'],
                        language=row['language'],origin=cast(str, p.hostname),check=check)
