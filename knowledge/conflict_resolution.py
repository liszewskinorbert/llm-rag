"""Server-owned resolution metadata, stored in KnowledgeReview.report and history."""
from copy import deepcopy
import hashlib
import json
from django.core.exceptions import ValidationError
from .models import Document
from .department_acl import department_filter, is_admin

LABELS = {'UNIQUE':'Unikalna wiedza', 'COMPLEMENTARY':'Wiedza uzupełniająca',
          'PARTIAL_OVERLAP':'Częściowe pokrycie', 'SEMANTIC_DUPLICATE':'Duplikat semantyczny',
          'NEW_VERSION':'Nowa wersja', 'CONTRADICTION':'Sprzeczność', 'UNCERTAIN':'Niepewne podobieństwo'}
KEEP = {'PARTIAL_OVERLAP', 'UNCERTAIN'}
MERGE = {'PARTIAL_OVERLAP','SEMANTIC_DUPLICATE','NEW_VERSION','UNCERTAIN'}
# A merge may not override a newly detected contradiction or uncertainty.
MERGE_OK = {'PARTIAL_OVERLAP','SEMANTIC_DUPLICATE','NEW_VERSION','UNIQUE','COMPLEMENTARY'}

def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()

def fingerprint(doc):
    return sha(json.dumps([doc.pk, doc.department_id, doc.owner_id, doc.index_revision,
                           doc.source_sha256, doc.file.name, sha(doc.normalized_text)], ensure_ascii=False))

def scope(doc, user):
    return Document.objects.filter(department_filter(user),department_id=doc.department_id,status='ready').exclude(pk=doc.pk)

def snapshots(doc,user):
    documents = scope(doc, user).only(
        "pk", "department_id", "owner_id", "index_revision", "source_sha256", "file", "normalized_text"
    )
    return {str(d.pk): fingerprint(d) for d in documents.iterator(chunk_size=50)}

def target(doc,user,pk,lock=False):
    qs=scope(doc,user)
    if lock: qs=qs.select_for_update()
    result=qs.filter(pk=pk).first()
    if not result: raise ValidationError('Dokument powiązany nie jest już dostępny w aktywnym indeksie.')
    return result

def merge_allowed(doc,user,other):
    return (other.owner_id==doc.owner_id or is_admin(user)) and not other.source_folder_id and not doc.source_folder_id and bool(other.normalized_text.strip())

def stamp(report,text,versions,previous=None):
    """Never accept model-generated decision metadata. Carry only unchanged decisions."""
    report=deepcopy(report)
    report.pop('resolutions',None)
    report['draft_hash']=sha(text)
    report['candidate_versions']=versions
    report['resolutions']={}
    for key,decision in (previous or {}).get('resolutions',{}).items():
        if valid_decision(report,key,decision):
            report['resolutions'][key]=deepcopy(decision)
    return report

def classification(report,key):
    return next((c.get('classification') for c in report.get('comparisons',[]) if str(c.get('id'))==str(key)),None)

def valid_decision(report,key,decision):
    if not isinstance(decision,dict): return False
    if not report.get('draft_hash') or decision.get('draft_hash')!=report['draft_hash']: return False
    version=report.get('candidate_versions',{}).get(str(key))
    if not version or decision.get('candidate_version')!=version: return False
    kind=classification(report,key)
    if decision.get('action')=='keep':
        return kind in KEEP and kind==decision.get('classification') and int(key) not in report.get('exact_ids',[])
    if decision.get('action')=='merge':
        return kind in MERGE_OK and decision.get('coverage_verified') is True
    return False

def active_decisions(report):
    return {k:d for k,d in report.get('resolutions',{}).items() if valid_decision(report,k,d)}

def reasons(report):
    if not report: return ['Brak raportu analizy.']
    active=active_decisions(report)
    result=['Kluczowy brak: '+str(f.get('label','')) for f in report.get('missing',[]) if f.get('critical')]
    result += ['Identyczna treść: dokument #'+str(pk) for pk in report.get('exact_ids',[]) if active.get(str(pk),{}).get('action')!='merge']
    for c in report.get('comparisons',[]):
        if c.get('classification') not in ('UNIQUE','COMPLEMENTARY') and str(c.get('id')) not in active:
            result.append('Dokument #'+str(c.get('id','?'))+' — '+LABELS.get(c.get('classification'),str(c.get('classification'))))
    return result

def assert_fresh(doc,report,lock=False):
    """Recheck decisions against current DB; called also inside index transaction."""
    decisions = active_decisions(report)
    if not decisions:
        return
    qs = Document.objects.filter(department_id=doc.department_id).exclude(pk=doc.pk)
    if lock:
        qs = qs.select_for_update()
    documents = qs.in_bulk([int(key) for key in decisions])
    for key, decision in decisions.items():
        other = documents.get(int(key))
        if not other or fingerprint(other)!=decision['candidate_version'] or not (other.status=='ready' or (decision['action']=='merge' and other.status=='superseded' and other.error=='Scalono z dokumentem #'+str(doc.pk))):
            raise ValidationError('Zmieniono dokument powiązany. Wymagana ponowna analiza i decyzja.')
        if decision['action']=='merge' and (other.source_folder_id or doc.source_folder_id):
            raise ValidationError('Scalanie dokumentów synchronizowanych jest niedozwolone.')

def retire_merged(doc,report):
    assert_fresh(doc,report,lock=True)
    for key,decision in active_decisions(report).items():
        if decision['action']=='merge':
            # Keep source, chunks and previous revision for inspection. RAG filters ready only.
            Document.objects.filter(pk=int(key),status='ready').update(status='superseded',error='Scalono z dokumentem #'+str(doc.pk))

def rows(doc,user,review):
    if not review: return []
    report = review.report
    comparisons = report.get("comparisons", [])
    if not comparisons:
        return []
    active = active_decisions(report)
    compared = scope(doc, user).in_bulk([c["id"] for c in comparisons])
    versions = report.get("candidate_versions", {})
    draft_unchanged = report.get("draft_hash") == sha(review.draft)
    result = []
    for c in comparisons:
        key, kind = str(c["id"]), c["classification"]
        other = compared.get(c["id"])
        fresh = bool(other and draft_unchanged and fingerprint(other) == versions.get(key))
        result.append({**c,'label':LABELS.get(kind,kind),'decision':active.get(key) if fresh else None,
                       'fresh':fresh,'can_keep':fresh and kind in KEEP and c['id'] not in report.get('exact_ids',[]),
                       'can_merge':fresh and kind in MERGE and merge_allowed(doc,user,other) and not any(d['action']=='merge' for d in active.values()),
                       'name':other.filename if other else 'Dokument niedostępny',
                       'recommendation': c.get('recommendation') or {'UNIQUE':'Zachowaj dokument.', 'COMPLEMENTARY':'Zachowaj oba dokumenty.', 'PARTIAL_OVERLAP':'Zachowaj oba, jeśli mają odrębne przeznaczenie; w przeciwnym razie scal.', 'SEMANTIC_DUPLICATE':'Scal lub zrezygnuj z nowego dokumentu.', 'NEW_VERSION':'Scal z zachowaniem obowiązujących faktów.', 'CONTRADICTION':'Wyjaśnij sprzeczne fakty przed indeksowaniem.', 'UNCERTAIN':'Porównaj źródła i podejmij świadomą decyzję.'}.get(kind,'')})
    return result
