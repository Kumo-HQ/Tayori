"""Keep recognizable encoded files out of model-facing data and source."""
import re

DATA_URI = re.compile(r"data:[^\s\"'<>]*?;base64,[A-Za-z0-9+/=_-]+",re.I)
BLOB = re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{1024,}={0,2}(?![A-Za-z0-9+/_-])")
MARKER = "[inline binary omitted; use an uploaded attachment ID]"

def clean_text(value):
    value=DATA_URI.sub(MARKER,value)
    # Also detect an entire line-wrapped opaque payload.
    compact=re.sub(r"\s+","",value)
    if len(compact)>=1024 and BLOB.fullmatch(compact):
        return MARKER
    return BLOB.sub(MARKER,value)

def clean(value):
    if isinstance(value,str): return clean_text(value)
    if isinstance(value,list): return [clean(v) for v in value]
    if isinstance(value,dict): return {clean_text(k):(MARKER if isinstance(v,str) and v and re.search(r"base[_-]?64",k,re.I) else clean(v)) for k,v in value.items()}
    return value

def reject(value):
    if clean(value)!=value:
        raise ValueError("Inline Base64/data URIs are not supported; upload the original file and use its attachment ID.")
