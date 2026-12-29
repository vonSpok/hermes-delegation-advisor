"""Short-lived text matching; retain only node IDs and peer indices."""
import re
from collections import Counter,defaultdict

_ACTION=r'(проверить|сверить|создать|реализовать|исправить|обновить|сохранить|review|check|test|create|implement|fix|update|save)'
_NAME=r'[\w][\w.-]{0,79}'
_TITLE=re.compile(fr'({_NAME}):\s*{_ACTION}\b')
_FILE=re.compile(fr'{_ACTION}\s+(?:файл\s+|file\s+)?`?({_NAME}\.\w{{1,10}})`?[.!]?')
_LINK=re.compile(r'\b(?:после|затем|потом|сначала|до|ждать|дождаться|только|завис\w*|общ\w*|итог\w*|предыдущ\w*|using|depends?|before|after|then|shared|once|from|merge)\b')

def annotate(rows):
    # No automatic inference across containers or from prose about a shared output.
    counts=Counter();groups=defaultdict(list)
    for n in rows:
        text=n['text'].strip().casefold()
        counts.update(set(re.findall(r'[\w.-]+',text.rstrip('.'))))
        if n['marked'] or n['parent'] or n['status']!='pending' or len(text)>320 or _LINK.search(text):continue
        m=_FILE.fullmatch(text)
        if m:action,name=m.groups();family=('file',action)
        else:
            m=_TITLE.match(text)
            if not m:continue
            name,action=m.groups();prefix,sep,_=name.partition('_')
            if not sep or re.search(r'[\w]+[_.][\w]+',text[m.end():]):continue
            family=('label',prefix,action)
        groups[family].append((name,n))
    for index,items in enumerate(groups.values()):
        for name,n in items:
            if counts[name]==1:n['peer_index']=index
