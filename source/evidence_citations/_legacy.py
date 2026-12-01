"""Mevcut uygulamadan davranışı ve yorumları korunarak ayrılan citation çekirdeği.

Uygulama bağımlılıkları yalnızca compat katmanında bağlanır. Yeni kullanım için
CitationEngine API'sini tercih edin. Bu modül iç API'dir.
"""
import json
import os
import re
import time
from urllib.parse import urlsplit
from ._runtime import fitz
from .errors import VerificationCancelled as RuntimeAkisHatasi


def ui_pdf_registry():
    raise RuntimeError("PDF registry is not bound; use CitationEngine or compat.bind_namespace")


# YENİ EKLENDİ - Luna kaynak notunu kullanılan parent chunklar ve gerçek web_search_call durumuna göre düzeltir
def kaynak_notunu_duzelt(cevap_metni, web_kullanildi, mevcut_parent_idler, pdf_adi, akis=False):
    cevap_metni = citation_strip_metadata(cevap_metni)
    matches = list(re.finditer(r"\[\[PDF_PARENTS:[\s\S]*?(?:\]\]|$)", citation_protocol_mask(cevap_metni)))
    for match in reversed(matches):
        cevap_metni = cevap_metni[:match.start()] + cevap_metni[match.end():]
    # YENİ EKLENDİ - Kullanıcıya yalnızca Luna'nın gerçekten kullandığını bildirdiği parent ID'ler gösterilir
    gorunen_satirlar = []
    kod_citi = None
    satirlar = cevap_metni.splitlines(keepends=True)
    for sira, satir in enumerate(satirlar):
        cit = re.match(r"^\s{0,3}(`{3,}|~{3,})", satir)
        if cit:
            isaret = cit.group(1)
            if kod_citi is None:
                kod_citi = isaret
            elif isaret[0] == kod_citi[0] and len(isaret) >= len(kod_citi):
                kod_citi = None
            gorunen_satirlar.append(satir)
            continue
        if kod_citi is not None:
            gorunen_satirlar.append(satir)
            continue
        satir = citation_strip_internal_notes(satir, streaming=akis and sira == len(satirlar)-1)
        duz_satir = re.sub(r"^(?:\s{0,3}#{1,6}\s+)?\s*", "", satir).replace("**", "").replace("__", "").strip()
        if re.match(r"^(?:Kaynak(?:lar)?\s*:|Web araması kullanıldı\s*[.!]?$)", duz_satir, re.IGNORECASE):
            continue
        if akis and sira == len(satirlar) - 1 and not satir.endswith(("\n", "\r")):
            olasi_not = duz_satir.casefold()
            if olasi_not and any(baslik.startswith(olasi_not) for baslik in ("kaynak:", "kaynaklar:", "web araması kullanıldı")):
                continue
        gorunen_satirlar.append(satir)
    return "".join(gorunen_satirlar).rstrip()


def runtime_alan(nesne, ad, varsayilan=None):
    return nesne.get(ad, varsayilan) if isinstance(nesne, dict) else getattr(nesne, ad, varsayilan)


def runtime_kaynaklar(ham_metin, parent_idler, parent_metinler, pdf_bilgisi, pdf_adi, cevap=None, baglam=False):
    secilenler = set(parent_idler) if baglam else set()
    if not baglam:
        marker = re.findall(r"\[\[PDF_PARENTS:([^\]]*)\]\]", citation_protocol_mask(ham_metin))
        if marker:
            secilenler = {int(p.strip()) for p in marker[-1].split(",") if p.strip().isdigit() and int(p.strip()) in parent_idler}
        else:
            secilenler = {row['parent_id'] for row in citation_metadata_records(ham_metin)
                          if type(row.get('parent_id')) is int and row['parent_id'] in parent_idler}
    kaynaklar = []
    for parent_id in sorted(secilenler):
        bilgi = pdf_bilgisi.get(parent_id, {})
        kaynaklar.append({
            "kind": "pdf", "title": pdf_adi, "parent_id": int(parent_id),
            "pages": bilgi.get("pages", []),
            "passage": parent_metinler.get(parent_id, ""),
            "segments": bilgi.get("segments", []),
            "role": "retrieved" if baglam else "cited",
        })
    urls = set()
    for item in runtime_alan(cevap, "output", []) or []:
        for part in runtime_alan(item, "content", []) or []:
            for annotation in runtime_alan(part, "annotations", []) or []:
                if runtime_alan(annotation, "type") != "url_citation":
                    continue
                url = runtime_alan(annotation, "url", "")
                try:
                    parsed = urlsplit(url)
                    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
                        continue
                except (TypeError, ValueError):
                    continue
                if url in urls:
                    continue
                urls.add(url)
                kaynaklar.append({"kind": "web", "title": runtime_alan(annotation, "title", "") or parsed.hostname, "url": url, "domain": parsed.hostname})
    return kaynaklar


def citation_embedding_metin(metin):
    metin = str(metin or "").replace("\u00ad", "")
    metin = re.sub(r"(?<=[^\W_])-\s*\r?\n\s*(?=[^\W_])", "", metin, flags=re.UNICODE)
    metin = re.sub(r"\s+", " ", metin).strip()
    return metin


def citation_gorunur_metin(metin):
    from evidence_citations._markdown import visible_text
    metin = re.sub(r"\[\[PDF_PARENTS:[^\]]*\]\]", "", str(metin or ""))
    return visible_text(metin)


def citation_cumle_parcalari(metin):
    metin = str(metin or "")
    parcalar = []
    desen = re.compile(r".+?(?:[.!?]+[”\"’']*(?=\s|$)|\n{2,}|$)", re.UNICODE | re.DOTALL)
    for eslesme in desen.finditer(metin):
        ham = eslesme.group(0).strip()
        temiz = citation_embedding_metin(ham)
        kelimeler = re.findall(r"[^\W_]+", temiz, re.UNICODE)
        if len(temiz) >= 36 and len(kelimeler) >= 6:
            parcalar.append({"raw": ham, "clean": temiz, "start": eslesme.start(), "end": eslesme.end()})
    return parcalar


# KAYNAK EŞLEŞTİRME MOTORU: Bu katman yalnızca cevaptaki atıfları gerçek PDF kanıtına bağlar.
# RAG retrieval, system prompt, E5/FAISS araması ve kullanılan parent tespiti değişmez.
# Benzerlik tek başına kanıt değildir: alan/değer kontrolleri ve benzersiz PDF konumu gerekir.
# KAYNAK MOTORU V2: Çeviri/parafraz ve tablolar için modelin cümleye bağlı özgün alıntısı alınır.
# Bu kayıt kaynak beyanıdır; yalnızca cited parent, değer kontrolleri ve gerçek PDF konumu doğrulanınca bağlanır.
# Ek API isteği yapılmaz. Eski system prompt ve retrieval akışı korunur; protokol ayrı mesajla eklenir.
def citation_generation_instructions():
    return '''PDF KAYNAK EŞLEŞTİRME PROTOKOLÜ:
PDF'ye dayanan açıklama cümleleri, liste maddeleri ve tablo satırları için kullandığın
özgün kanıtı kaydet. Cevabı kullanıcının dilinde doğal biçimde yaz; kaynak alıntısını
çevirme: BAĞLAM'daki ilgili parent içinden kısa, kesintisiz ve birebir kopyala.
Alıntı yalnızca anahtar kelime, sayı veya bütün parent olmasın; cümledeki iddiayı
destekleyen en küçük yeterli cümle/alan/tablo satırı olsun. "Bu depozito", "this
deposit" veya benzeri bir gönderme varsa, tutarı ve hangi ödemeyi anlattığını
belirleyen önceki cümleyi de aynı kesintisiz alıntıya ekle. Koşul, istisna,
zorunluluk veya birim alıntının dışında kalmasın. Kaynakta karşılığı olmayan
giriş veya sonuç cümlelerini olgu gibi yazma. Bir cümle için birden
çok pasaj gerekiyorsa ayrı kayıtlar ekle. Kişi, alan, tarih, fiyat, koşul, istisna
ve olumsuzlukları doğru eşleştir. İlgisiz veya sadece getirilen parent'ı kaynak yazma.
Görsel, web veya genel sohbet bilgisini PDF'ye atfetme. Web atıflarını mevcut biçimde koru.
Cevabın sonuna önce gerçekten kullandığın parent ID'lerini [[PDF_PARENTS:34,41]]
biçiminde, hiç PDF kullanmadıysan [[PDF_PARENTS:NONE]] biçiminde yaz.
Ardından tek bir JSON nesnesini aşağıdaki gizli protokolle ekle; kod bloğu kullanma:
[[PDF_CITATIONS:{"citations":[{"answer":"Cevapta yazdığın cümlenin TAM görünür metni.","parent_id":34,"quote":"İlgili parent'tan kısa özgün alıntı."}]}]]
PDF bilgisi kullanıldıysa parent listesi tek başına yeterli değildir; ilgili
cümlelerin alıntı kayıtlarını aynı yanıtta tamamla. Cevap Türkçe, PDF İngilizce
veya Fransızca olsa da answer cevap dilinde, quote PDF'nin özgün dilinde kalır.
answer, senin cevabındaki cümle/liste maddesiyle aynı olmalı; Markdown bold işaretleri
ve liste imi hariç metni değiştirme. answer alanına yeni bir özet/çeviri yazma.
TABLO: Her veri satırı için answer alanına son hücrenin TAM görünür metnini;
table_row alanına o satırın bütün hücrelerinin görünür metinlerini sırayla yaz:
{"answer":"120 €","table_row":["A tipi","Tek kişilik","120 €"],"parent_id":34,"quote":"Type A single room 120 EUR"}
Tablo başlığını kaynaklandırma. Aynı fiyat farklı satırlarda geçiyorsa table_row
zorunludur. Alıntı satırın bütün iddialarını karşılamıyorsa gereken diğer pasajı da
ekle. Desteklenen açıklama maddelerini ve tablo satırlarını kayıtsız bırakma.
Paragraf cümlelerini de tek tek kontrol et: kaynağı bulunan hiçbir olgusal
cümleyi atlama; başlıklar için citation üretme.
İçindekiler veya konu özeti anlatırken de her açıklayıcı liste maddesini ayrı
kaynaklandır. Giriş cümlesine verilen alıntı, altındaki maddelere otomatik geçmez.
Aynı bilgi cevapta yeniden geçerse yeni yazılan ifadeye de kayıt ekle; önceki
paragrafın kaydı daha sonraki kısa fiyat/alan maddesini kapsamaz.
JSON'u kapatmadan önce görünür cevaptaki her olgusal cümle ve liste maddesinin
karşısında kendi answer kaydı bulunduğunu kontrol et. Başlıkları bu sayıya katma.
Bir fiyatın yanında aylık/haftalık/yıllık yazmıyorsa komşu satırdan dönem aktarma;
cevapta yalnız belgede açıkça verilen tutarı ve dönemi söyle.
Kısa alan/değer maddeleri de ayrı iddialardır: ad, öğrenci numarası, INE,
akademik yıl ve başlangıç tarihi gibi alanların HER BİRİ için kayıt oluştur.
"Kayıt dönemi: ... akademik yılı" ve "Kayıtlı alan: ..." gibi kısa maddeleri de
ayrı ayrı kaynaklandır. quote, alanın özgün etiketini ve değerini birlikte içersin;
örneğin "Année universitaire : 2026/2027" veya "Formation : Informatique".
Bir listenin yalnız son maddesine kayıt eklemek önceki maddeleri kaynaklandırmaz.
Kaynak yoksa citations boş liste olsun. JSON'u eksiksiz kapat; ardından başka metin yazma.
Aynı answer için ayrı kanıtlar varsa her kayda supports alanını ekle; supports,
answer içindeki o alıntının desteklediği ifadenin birebir alt dizgesi olmalıdır.
Başlangıç tarihi ve değişim süresi farklı alanlarda yazıyorsa aynı answer için
iki kayıt oluştur: biri tarih ifadesini, diğeri süre ifadesini supports olarak taşısın.
"olup" ile bağlanan cümlelerde de bu kural geçerlidir. Akademik yıl ve öğrenci
statüsü ayrı pasajlardaysa bunları da ayrı supports kayıtlarıyla ilişkilendir.
Alıntının özgün tarih/süre/yıl yazımını koru; cevap diline çevirip quote'a yazma.
Aynı cümle cevabın farklı yerlerinde aynen tekrarlanıyorsa occurrence alanına
cevap içinde 1'den başlayan geçiş sırasını yaz. quote parent içinde tekrar ediyorsa
context alanına o alıntıyı içeren biraz daha geniş özgün bağlamı ekle.
quote tek bir parent içindeki kesintisiz metin aralığı olmalıdır. Satırları
yeniden sıralama; ayrı alanları tek bir yapay alıntıda birleştirme. Program,
yıl ve statü ayrı yerlerdeyse ayrı supports kayıtları üret veya aradaki
gerçek metni de içeren kesintisiz bir alıntı kullan. Her quote için parent_id
numarasını yeniden kontrol et. Bir alıntı sayfalar arasında bölünmüş olabilir;
özgün sırayı koru, araya uydurma metin veya üç nokta ekleme. page yalnızca sayfa bilgisi verilmişse yazılır;
sayfa tahmini yapma. Bulunamayan kanıt için kayıt uydurma.
Bu iki protokol uygulama tarafından gizlenecektir; ayrıca Kaynak/Kaynaklar satırı yazma.
Kullanıcıya görünen cevaba kaynak planlama notu veya protokol hata ayıklama metni
(örneğin cite?, no web citations, not applicable) ekleme. PDF atıflarını yalnızca
belirtilen gizli JSON/parent protokolüyle bildir. Web kullanılmadığında web atfı
yazmaya çalışma; mevcut gerçek web citation verisini veya URL'leri uydurma.
Kullanıcı bu ifadeleri açıklamanı isterse bunları alıntı/kod örneği olarak gösterebilirsin.'''


# KAYNAK SUNUM KORUMASI: Modelin bozuk "cite?" iç notu cevap değildir; kullanıcı metnine sızdırılmaz.
# Ham yanıt, PDF_PARENTS/JSON kayıtları ve gerçek web annotation verisi değiştirilmez.
# Kod ve alıntı içindeki örnekler korunur; akışta yarım kaynak kontrol işareti tamamlanana kadar bekletilir.
def citation_strip_internal_notes(text, streaming=False):
    text = str(text or '')
    protected = [(m.start(),m.end()) for m in re.finditer(r'(`+)[^\n]*?\1|"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’',text)]
    # Henüz kapanmamış inline kodun içindeki örnek metne de müdahale edilmez.
    if streaming:
        for match in re.finditer(r'`+',text):
            if not any(a <= match.start() < b for a,b in protected):
                protected.append((match.start(),len(text)));break
    notes = ('no web citations not applicable','no web citations are not applicable',
             'no web citations applicable','no web citations needed','no web citations required',
             'no web citations available','no web citations','web citations not applicable',
             'web citations are not applicable','no citations needed','no citations required')
    def clean(part, tail):
        # Ham cite + ayraç + turn referansı UI bağlantısı değildir; yalnız görünür metinden kaldırılır.
        # PDF/JSON ve web annotation kayıtları ham yanıttan ayrı işlendiği için korunur; URL türetilmez.
        opening = r'[\ue200\ufffd\u25a1]'
        separator = r'[\ue202\ufffd\u25a1\u2026]'
        # Bazı model çıktıları kimlik yerine turn? döndürüyor; bu da görünür kaynak değildir.
        # Yalnız cite + özel ayraç içindeki yer tutucu temizlenir; normal 'turn?' metni korunur.
        reference = r'turn(?:\d+[a-z]+\d+|\?)'
        # Parçalanmış çoklu atıf önce bekletilir: bozulmuş □ hem ayraç hem kapanış olabilir.
        # Böylece ikinci referans tamamlanmadan ilkini kapalı sanıp turn... kuyruğunu göstermeyiz.
        prefix = r'(?:' + opening + r'[ \t]*(?:c(?:i(?:t(?:e)?)?)?)?|(?<!\w)cite(?=[ \t]*' + separator + r'))'
        partial_reference = r'(?:t(?:u(?:r(?:n(?:\d*(?:[a-z]+\d*)?|\?))?)?)?)?'
        pending = prefix + r'(?:[ \t]*' + separator + r'[ \t]*' + reference + r')*'
        pending += r'(?:[ \t]*' + separator + r'[ \t]*' + partial_reference + r')?[ \t]*(\r?\n)?\Z'
        def hide_pending(match):
            # Tek başına kare/bozuk karakter bitmiş metinde normal içerik olabilir.
            if not streaming and match.group().strip() in ('\ufffd', '\u25a1'):
                return match.group()
            return match.group(1) or ''
        part = re.sub(pending, hide_pending, part, flags=re.I)
        marker = r'(?:' + opening + r'[ \t]*|(?<!\w))cite(?:[ \t]*' + separator + r'[ \t]*' + reference + r')+[ \t]*'
        # Kapanış eksikse yalnız tanınan referansları sil; ardından gelen normal cümleyi yutma.
        part = re.sub(marker + r'(?:[\ue201\ufffd\u25a1]|(?=[\s.,;:!?)\]]|$))', '', part, flags=re.I)
        part = re.sub(r'[\ue200\ufffd\u25a1]\s*cite\?[^\n\ue201]*?(?:\ue201|[.!](?=\s|$)|$)', '', part, flags=re.I)
        alternatives = '|'.join(re.escape(note).replace(r'\ ',r'\s+') for note in sorted(notes,key=len,reverse=True))
        part = re.sub(r'(?<!\S)cite\?\s*(?:'+alternatives+r')(?=\s*(?:[.!?](?:\s|$)|$))\s*[.!?]?', '', part, flags=re.I)
        if tail and streaming:
            match = re.search(r'(?<!\S)(c(?:i(?:t(?:e\??)?)?)?(?:\?\s*[^\n]*)?)$',part,re.I)
            if match:
                pending = re.sub(r'\s+',' ',match.group()).casefold().strip()
                if any(('cite? '+note).startswith(pending) for note in notes):
                    part = part[:match.start()]
        return part
    result, cursor = [], 0
    for start,end in sorted(protected):
        if start < cursor: continue
        result.append(clean(text[cursor:start],False));result.append(text[start:end]);cursor=end
    result.append(clean(text[cursor:],True))
    return ''.join(result)


# [D25] Kod ve alıntı örneklerini aynı uzunlukta boşluklarla maskeler; gerçek metni değiştirmez.
# Böylece kaynak işareti araması doğru konumu bulur; örnek kod cevap kesilmesine yol açmaz.
def citation_protocol_mask(text):
    """Hide code/quoted examples without changing source offsets."""
    text = str(text or "")
    spans, fence, start, offset = [], None, 0, 0
    for line in text.splitlines(keepends=True):
        match = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if match:
            run = match.group(1)
            if fence is None:
                fence, start = run, offset
            elif run[0] == fence[0] and len(run) >= len(fence) and not line[match.end():].strip():
                spans.append((start, offset + len(line)))
                fence = None
        offset += len(line)
    if fence is not None:
        spans.append((start, len(text)))
    chunks, cursor = [], 0
    for left, right in spans + [(len(text), len(text))]:
        part = text[cursor:left]
        # Equal-length backtick runs; an unfinished inline code span is protected too.
        pattern = r'(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)|"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’'
        part = re.sub(pattern, lambda match: " " * len(match.group()), part)
        opening = re.search(r'`+', part)
        if opening:
            part = part[:opening.start()] + " " * (len(part) - opening.start())
        chunks.extend((part, " " * (right-left)))
        cursor = right
    return "".join(chunks)


def citation_strip_metadata(text):
    # JSON akışının yarım kalması veya marker'ın tokenlar arasında bölünmesi UI'ya sızdırılmaz.
    text = str(text or "")
    marker = "[[PDF_CITATIONS:"
    masked = citation_protocol_mask(text)
    position = masked.find(marker)
    if position >= 0:
        text = text[:position]
        masked = masked[:position]
    for prefix in (marker, "[[PDF_PARENTS:"):
        for length in range(min(len(text), len(prefix) - 1), 0, -1):
            if masked.endswith(prefix[:length]):
                return text[:-length]
    return text


# EŞZAMANLI KAYNAK HAZIRLIĞI: Cevap akarken yalnızca saf metin hesapları hazırlanır.
# Retrieved parent burada adaydır, kaynak beyanı değildir. Nihai cited listesi, tam JSON,
# iddia kontrolleri ve gerçek PDF koordinatları yine cevap tamamlanınca doğrulanır.
# İşçi PDF/MuPDF nesnelerine dokunmaz; belge erişimi mevcut istek iş parçacığında kalır.
# Tek bekleyen snapshot eski işi biriktirmez. Önbellek bu isteğe özeldir ve boyutu sınırlıdır.
def citation_prepare_context(cancel=None):
    import threading
    return {"cancel": cancel, "lock": threading.Lock(), "cache": {}, "cache_chars": 0,
            "hits": 0, "misses": 0, "worker_ms": 0.0, "snapshots": 0}


def citation_check_cancel(prepared):
    cancel = prepared.get("cancel") if prepared else None
    if cancel is not None and cancel.is_set():
        raise RuntimeAkisHatasi("cancelled", "Yanıt durduruldu.")


# KAYNAK ÖNBELLEĞİ: Yalnız bu sorunun saf metin hesaplarını sınırlı boyutta saklar.
# calculate callback’i aynı çağrıda çalışır; döngü lambda’ları sonraki iterasyona ertelenmez.
def citation_cached(prepared, key, calculate):
    if prepared is None:
        return calculate()
    citation_check_cancel(prepared)
    with prepared["lock"]:
        if key in prepared["cache"]:
            prepared["hits"] += 1
            return prepared["cache"][key]
        prepared["misses"] += 1
    value = calculate()
    # Uzun/çok sayıda metin cache'i doldurursa doğrulama atlanmaz; normal hesaplamaya devam edilir.
    cost = sum(len(item) for item in key if isinstance(item, str))
    with prepared["lock"]:
        if key not in prepared["cache"] and len(prepared["cache"]) < 8192 and prepared["cache_chars"] + cost <= 2000000:
            prepared["cache"][key] = value
            prepared["cache_chars"] += cost
    return value


def citation_text_profile(text):
    dates = citation_date_values(text)
    remaining = text
    for date in reversed(sorted(dates, key=lambda d: d["start"])):
        remaining = remaining[:date["start"]] + " " + remaining[date["end"]:]
    return {"normalized": citation_normalize(text), "fields": citation_fields(text), "dates": dates,
            "numbers": set(re.findall(r"\b\d+(?:[.,]\d+)?\b", remaining))}


def citation_cached_evidence(prepared, answer, candidate):
    return citation_cached(prepared, ("evidence", answer, candidate["text"]),
                           lambda: citation_evidence(answer, candidate, prepared))


def citation_cached_source_index(prepared, source):
    # İndeks anahtarı parent ID kadar metni de içerir; değişen kaynak eski indeksi kullanamaz.
    text_key = json.dumps(source.get("segments") or [], ensure_ascii=False, sort_keys=True)
    return citation_cached(prepared, ("source_index", source["parent_id"], text_key), lambda: citation_source_index(source))


def citation_candidates(sources, prepared=None):
    candidates, seen = [], set()
    for source in sources:
        citation_check_cancel(prepared)
        segments = source.get("segments") or [{"text": source.get("passage", ""), "page": (source.get("pages") or [None])[0] if isinstance(source.get("pages"), list) and len(source["pages"]) == 1 else None}]
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            raw = str(segment.get("text", ""))
            units = citation_cached(prepared, ("source_units", raw), lambda: citation_source_units(raw))
            for text in units:
                key = (source["parent_id"], segment.get("page"), text)
                if key not in seen:
                    seen.add(key)
                    candidates.append({"parent_id": source["parent_id"], "page": segment.get("page"), "text": text})
    return candidates


def citation_preview_records(raw):
    # Kapanmış JSON kayıtları yalnızca ön hesaplama içindir. Eksik/bozuk bir protokol asla
    # yayınlanmaz: finalde citation_metadata_records() tüm zarfı yeniden ve sıkı doğrular.
    marker = "[[PDF_CITATIONS:"
    position = citation_protocol_mask(raw).find(marker)
    if position < 0:
        return []
    payload = raw[position + len(marker):]
    if len(payload) > 250000:
        return []
    opening = re.match(r'\s*\{\s*"citations"\s*:\s*\[', payload)
    if not opening:
        return []
    decoder, cursor, records = json.JSONDecoder(), opening.end(), []
    try:
        for _ in range(256):
            while cursor < len(payload) and payload[cursor].isspace():
                cursor += 1
            if cursor >= len(payload) or payload[cursor] == "]":
                break
            entry, cursor = decoder.raw_decode(payload, cursor)
            if isinstance(entry, dict):
                records.append(entry)
            while cursor < len(payload) and payload[cursor].isspace():
                cursor += 1
            if cursor >= len(payload) or payload[cursor] != ",":
                break
            cursor += 1
    except (ValueError, TypeError, RecursionError):
        pass
    return records


def citation_prepare_start(sources, cancel=None):
    import threading
    from evidence_citations._candidate_filter import queries, candidate_view, may_support
    prepared = citation_prepare_context(cancel)
    job = {"prepared": prepared, "stop": threading.Event(), "wake": threading.Event(),
           "lock": threading.Lock(), "latest": None, "thread": None}
    candidates_sources = [source for source in sources if isinstance(source, dict) and source.get("kind") == "pdf" and type(source.get("parent_id")) is int]
    if not candidates_sources:
        return job

    def worker():
        started = None
        try:
            candidates = citation_candidates(candidates_sources, prepared)
            indexed = []
            for candidate in candidates:
                if job["stop"].is_set():
                    return
                indexed.append((candidate, *candidate_view(globals(), prepared, candidate)))
            completed_answers = set()
            while not job["stop"].is_set():
                citation_check_cancel(prepared)
                job["wake"].wait(.1)
                job["wake"].clear()
                with job["lock"]:
                    snapshot, job["latest"] = job["latest"], None
                if snapshot is None:
                    continue
                started = time.perf_counter()
                visible, raw = snapshot
                records = citation_preview_records(raw)
                for entry in records:
                    if job["stop"].is_set():
                        return
                    claim, quote = entry.get("answer"), entry.get("quote")
                    if not isinstance(claim, str) or not isinstance(quote, str) or not 2 <= len(claim) <= 6000 or not 4 <= len(quote) <= 2400:
                        continue
                    claim, quote = citation_gorunur_metin(claim).strip(), quote.strip()
                    citation_cached_evidence(prepared, claim, {"text": quote})
                    citation_cached(prepared, ("conflict", claim, quote), lambda: citation_value_conflict(claim, quote))
                    supports = entry.get("supports")
                    if isinstance(supports, str) and len(supports) <= 6000:
                        citation_cached(prepared, ("conflict", supports, quote), lambda: citation_value_conflict(supports, quote))
                # Son, henüz yazılan birim değişebilir; değişse bile cache yalnızca birebir metinle kullanılır.
                answers = citation_units(visible)
                if answers and not visible.endswith(("\n", ".", "!", "?")):
                    answers = answers[:-1]
                for answer in answers:
                    if answer in completed_answers:
                        continue
                    from evidence_citations._candidate_filter import statement_key
                    for part, needle, fields in queries(globals(), answer, prepared):
                        statement = statement_key(needle, prepared)
                        for candidate, surface, source_fields in indexed:
                            if job["stop"].is_set():
                                return
                            if 4 <= len(candidate["text"]) <= 2400 and may_support(needle, fields, surface, source_fields, prepared=prepared, statement=statement):
                                citation_cached_evidence(prepared, part, candidate)
                    completed_answers.add(answer)
                for source in candidates_sources:
                    if job["stop"].is_set():
                        return
                    citation_cached_source_index(prepared, source)
                with prepared["lock"]:
                    prepared["worker_ms"] += (time.perf_counter() - started) * 1000
                    prepared["snapshots"] += 1
                started = None
                # Snapshot'lar 100 ms aralıkla birleştirilir; her token için yeni iş/thread açılmaz.
                job["stop"].wait(.1)
        except Exception as error:
            with prepared["lock"]:
                prepared["worker_error"] = type(error).__name__
        finally:
            if started is not None:
                with prepared["lock"]:
                    prepared["worker_ms"] += (time.perf_counter() - started) * 1000

    job["thread"] = threading.Thread(target=worker, name="citation-prepare", daemon=True)
    job["thread"].start()
    return job


def citation_prepare_feed(job, visible, raw):
    if job["thread"] is not None and not job["stop"].is_set():
        with job["lock"]:
            job["latest"] = (visible, raw)
        job["wake"].set()


def citation_prepare_stop(job):
    if job is None:
        return
    job["stop"].set()
    job["wake"].set()
    thread = job["thread"]
    if thread is not None:
        thread.join(timeout=.15)
    with job["lock"]:
        job["latest"] = None


def citation_metadata_records(raw):
    marker = "[[PDF_CITATIONS:"
    position = citation_protocol_mask(raw).find(marker)
    if position < 0:
        return []
    payload = raw[position + len(marker):].lstrip()
    if len(payload) > 250000:
        return []
    try:
        data, end = json.JSONDecoder().raw_decode(payload)
        if not payload[end:].lstrip().startswith("]]") or not isinstance(data, dict):
            return []
        records = data.get("citations", [])
        return [row for row in records[:256] if isinstance(row, dict)] if isinstance(records, list) else []
    except (ValueError, TypeError, RecursionError):
        return []


def citation_table_cells(line):
    line = str(line or "").strip()
    if "|" not in line:
        return []
    cells = re.split(r"(?<!\\)\|", line.strip("|"))
    cells = [citation_gorunur_metin(cell.replace(r"\|", "|")).strip() for cell in cells]
    return cells if len(cells) > 1 and not all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells) else []


# KANIT SAĞLAMLAŞTIRMA: Sayı kümesi eşitliği tek başına yeterli değildir. Her değer birimi,
# ödeme/alan rolü, alt-üst sınırı ve ödeme dönemiyle birlikte kendi alıntısında doğrulanır.
# Belirsiz binlik/ondalık ayıracı tahmin edilmez; yalnızca aynı yazım veya açık biçim kabul edilir.
def citation_fold(text):
    import unicodedata
    return ''.join(c for c in unicodedata.normalize('NFKD', str(text or '').casefold().replace('ı', 'i')) if not unicodedata.combining(c))


def citation_number(raw):
    from decimal import Decimal, InvalidOperation
    raw = re.sub(r'\s+', '', raw).replace('−', '-')
    if ',' in raw and '.' in raw:
        decimal = ',' if raw.rfind(',') > raw.rfind('.') else '.'
        groups, fraction = raw.rsplit(decimal, 1)
        grouping = '.' if decimal == ',' else ','
        if not re.fullmatch(r'[+-]?\d{1,3}(?:' + re.escape(grouping) + r'\d{3})+', groups):
            return 'invalid:' + raw
        raw = groups.replace(grouping, '') + '.' + fraction
    elif ',' in raw or '.' in raw:
        separator = ',' if ',' in raw else '.'
        if raw.count(separator) > 1:
            if not re.fullmatch(r'[+-]?\d{1,3}(?:' + re.escape(separator) + r'\d{3})+', raw):
                return 'invalid:' + raw
            raw = raw.replace(separator, '')
        elif len(raw.rsplit(separator, 1)[1]) == 3:
            return 'ambiguous:' + raw
        else:
            raw = raw.replace(',', '.')
    try:
        number = Decimal(raw)
    except InvalidOperation:
        return 'invalid:' + raw
    # normalize() rounds to the context precision (28 digits by default), so two different amounts
    # with longer coefficients compared equal (0.8.0.dev35, Astra round 18). A longer coefficient is
    # canonicalized exactly (trailing zeros moved into the exponent); others keep normalize().
    # Since 0.8.0.dev37 every finite coefficient is canonicalized exactly (normalize() could also
    # round by the context's exponent range); a zero keeps its sign with exponent 0, as normalize().
    if number.is_finite():
        sign, digits, exponent = number.as_tuple()
        if not any(digits):
            return str(Decimal((sign, (0,), 0)))
        while len(digits) > 1 and digits[-1] == 0:
            digits, exponent = digits[:-1], exponent + 1
        return str(Decimal((sign, digits, exponent)))
    try:
        return str(number.normalize())
    except InvalidOperation:
        return 'invalid:' + raw


def citation_quantity_facts(text):
    from evidence_citations._academic import academic_year_facts
    text = str(text or '')
    academic_years = academic_year_facts(text, citation_fold)
    for item in reversed(academic_years):
        text = text[:item['start']] + ' ' * (item['end'] - item['start']) + text[item['end']:]
    for item in reversed(sorted(citation_date_values(text), key=lambda row: row['start'])):
        text = text[:item['start']] + ' ' * (item['end'] - item['start']) + text[item['end']:]
    from evidence_citations._linguistics import semantic_lines
    text = citation_fold(semantic_lines(text))
    from evidence_citations._money import money_spans
    money = money_spans(text)
    entities = citation_entity_anchors(text)
    text = re.sub(r'\b[a-z]+\d+(?:\s+bis\s+\d+)?\b', lambda m:' '*len(m.group()), text)
    words = {word: str(number) for number, group in enumerate(['zero sifir', 'one bir un une', 'two iki deux', 'three uc trois', 'four dort quatre', 'five bes cinq', 'six alti', 'seven yedi sept', 'eight sekiz huit', 'nine dokuz neuf', 'ten on dix', 'eleven onbir onze', 'twelve oniki douze']) for word in group.split()}
    units = {
        'EUR': r'€|\b(?:eur|euros?|avro)\b', 'USD': r'\$|\b(?:usd|dollars?|dolar)\b',
        'TRY': r'₺|\b(?:try|tl|lira)\b', 'GBP': r'£|\b(?:gbp|pounds?|sterlin)\b',
        '%': r'%|\b(?:percent|percentage|yuzde|pour cent)\b',
        'month': r'\b(?:ay(?:lik)?|months?|mois)\b', 'year': r'\b(?:yil(?:lik)?|sene|years?|ans?|annees?)\b',
        'day': r'\b(?:gun(?:luk)?|days?|jours?)\b', 'week': r'\b(?:hafta(?:lik)?|weeks?|semaines?)\b',
        'hour': r'\b(?:saat(?:lik)?|hours?|heures?)\b', 'minute': r'\b(?:dakika|minutes?)\b',
        'room': r'\b(?:oda(?:lar)?|rooms?|chambres?)\b',
        'kg': r'\b(?:kg|kilograms?|kilogramme?s?)\b', 'g': r'\b(?:g|grams?|grammes?)\b',
        'km': r'\b(?:km|kilometres?|kilometers?)\b', 'm': r'\b(?:m|metres?|meters?)\b',
    }
    roles = {
        'deposit': r'\b(?:depozito\w*|deposit\w*|caution|security deposit)\b',
        'fee': r'\b(?:idari ucret\w*|administration fee|administrative fee|frais (?:administratifs|de dossier)|fees?|ucret\w*)\b',
        'rent': r'\b(?:kira\w*|rents?|loyer\w*)\b', 'discount': r'\b(?:indirim\w*|discount\w*|reduction\w*)\b',
        'balance': r'\b(?:bakiye\w*|balance|solde)\b',
        'single-room': r'\b(?:tek kisilik oda|single rooms?|chambre individuelle)\b',
        'double-room': r'\b(?:cift kisilik oda|double rooms?|chambre double)\b',
    }
    unit_hits = [(m.start(), m.end(), unit) for unit, pattern in units.items() for m in re.finditer(pattern, text)]
    role_hits = [(m.start(), m.end(), role) for role, pattern in roles.items() for m in re.finditer(pattern, text)]
    numeric = r'(?<![\w.,])(?:[+−-](?=\d))?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*)(?!\w)'
    hits = [(m.start(), m.end(), m.group(), False) for m in re.finditer(numeric, text)]
    unit_tail = r'\s+(?:(?:single|double|tek kisilik|cift kisilik)\s+)?(?:' + '|'.join(pattern for pattern in units.values()) + r')'
    for match in re.finditer(r'\b(' + '|'.join(words) + r')\b(?=' + unit_tail + ')', text):
        hits.append((match.start(), match.end(), words[match.group()], True))
    # DÜZELTME [D54]: "a room" İngilizcede tek bir odadır. Türkçe "bir oda"
    # iddiasını sırf kaynakta rakam/"one" yok diye çelişkili sayma. Kural yalnız
    # tekil room içindir; çoğul "rooms" veya ilgisiz "a" kullanımları sayılmaz.
    for match in re.finditer(r'\ba\b(?=\s+(?:(?:single|double)\s+)?room\b)', text):
        hits.append((match.start(), match.end(), '1', True))
    # "single room" / "double room" tek bir oda belirtir; iki kişilik oda iki oda demek değildir.
    for start, end, role in role_hits:
        if role in ('single-room', 'double-room') and not any(0 <= start - b <= 12 and not text[b:start].strip() for a,b,_,_ in hits):
            hits.append((start, start, '1', True))
    hits.sort()
    facts = []
    boundaries = [m.span() for m in re.finditer(r';|\n|(?<!\d),(?!\d)|(?<=[.!?])\s+|\b(?:and|ve|et)\b', text)]
    for index, (start, end, raw, spelled) in enumerate(hits):
        left = max([0] + [b for a,b in boundaries if b <= start])
        right = min([len(text)] + [a for a,b in boundaries if a >= end])
        # Komşu tutarın isim/alanını ödünç alma; aynı yan cümlede en yakın rol kullanılır.
        nearby = [(max(a-end, start-b, 0), role) for a,b,role in role_hits if a >= left and b <= right and not any(c >= min(end,b) and d <= max(start,a) and c != start for c,d,_,_ in hits)]
        nearby.sort()
        role = nearby[0][1] if nearby and nearby[0][0] <= 42 else None
        unit = None
        for a,b,name in sorted(unit_hits, key=lambda row: max(row[0]-end, start-row[1], 0)):
            if a >= end and re.fullmatch(r'\s*(?:tek kisilik|cift kisilik|single|double)?\s*', text[end:a]):
                unit = name; break
            if b <= start and not text[b:start].strip() and name in ('EUR','USD','TRY','GBP','%'):
                unit = name; break
        if start == end and role in ('single-room','double-room'):
            unit = 'room'
        if unit == 'room':
            row_roles = [(a,b,r) for a,b,r in role_hits if r in ('single-room','double-room') and a >= end and a-end < 16]
            if row_roles: role = min(row_roles, key=lambda row:row[0])[2]
        qualifier = 'exact'
        prefix = text[max(left, start-28):start]
        if re.search(r'\b(?:en az|at least|minimum(?: of)?|au moins)\s*$', prefix): qualifier = 'min'
        if re.search(r'\b(?:en fazla|en cok|at most|up to|maximum(?: of)?|au plus)\s*$', prefix): qualifier = 'max'
        period = None
        period_hits = []
        patterns = {
            'month': r'\baylik\b|\bmonthly\b|\bper month\b|\bpar mois\b|/\s*(?:months?|mois)\b',
            'year': r'\byillik\b|\bannual(?:ly)?\b|\byearly\b|\bper year\b|\bpar an\b|/\s*(?:years?|ans?)\b',
            'week': r'\bhaftalik\b|\bweekly\b|\bper week\b|\bpar semaine\b|/\s*(?:weeks?|semaines?)\b',
            'day': r'\bgunluk\b|\bdaily\b|\bper day\b|\bpar jour\b|/\s*(?:days?|jours?)\b',
        }
        for name, pattern in patterns.items():
            for m in re.finditer(pattern, text[left:right]):
                a, b = left+m.start(), left+m.end()
                # Never borrow a period across another amount; range endpoints
                # share their period explicitly in the range pass below.
                if not any(c >= min(end,b) and d <= max(start,a) and c != start for c,d,_,_ in hits):
                    period_hits.append((max(a-end, start-b, 0), name))
        if period_hits:
            period = min(period_hits)[1]
        prior_entities = [label for a,b,label in entities if b <= start]
        entity = prior_entities[-1] if prior_entities else None
        amount = next((item for a,b,item in money if a == start and b == end), None)
        if amount is not None:
            unit = amount.currency
        facts.append(dict(value=amount.value if amount else citation_number(raw),unit=unit,role=role,entity=entity,qualifier=qualifier,period=period,start=start,end=end))
    # Aralık iki bağımsız eşitlik değildir. "50–100" ifadesi "ücret tam 50" iddiasını doğrulamaz.
    facts = sorted(facts + academic_years, key=lambda item: item["start"])
    for a,b in zip(facts,facts[1:]):
        between = text[a['end']:b['start']].strip()
        between = re.sub(r'€|\$|£|₺|\b(?:eur|usd|try|gbp|euro)\b','',between).strip()
        prefix = text[max(0,a['start']-14):a['start']]
        is_range = bool(re.fullmatch(r'[-–—−]|to|ile',between)) or (between in ('and','et','ve') and re.search(r'\b(?:between|entre)\s*$',prefix))
        if not between and text[b['start']:b['start']+1] in ('-','−') and b['value'].startswith('-'):
            is_range = True
            b['value'] = b['value'][1:]
        if is_range:
            a['qualifier'],b['qualifier'] = 'range-low','range-high'
            if not a['unit']: a['unit']=b['unit']
            if not b['unit']: b['unit']=a['unit']
            if not a['role']: a['role']=b['role']
            if not b['role']: b['role']=a['role']
            if not a['period']: a['period']=b['period']
            if not b['period']: b['period']=a['period']
    for fact in facts:
        if fact['unit'] not in ('EUR','USD','TRY','GBP'):
            fact['period'] = None
    return facts


# GÖRÜNÜR METİN İNDEKSİ: Konum ararken noktalama, para işareti ve e-posta/kimlik ayraçları silinmez.
# Yalnızca Unicode sunum biçimi, boşluk ve harfler arasındaki PDF satır-sonu hecelemesi normalize edilir.
# Cevap ankrajı da tarayıcıdaki aynı kuralla doğrulanır; bir yanlış değere benzeyen kayıt başka cümleye bağlanmaz.
def citation_surface_index(text):
    import unicodedata
    text = str(text or '')
    breaks = {index for match in re.finditer(r'[^\W\d_][\u0300-\u036f]*([-\u2010\u00ad]\s*\r?\n\s*)(?=[^\W\d_])',text) for index in range(match.start(1),match.end(1))}
    chars, positions = [], []
    if text.isascii() and not breaks:
        previous_end = 0
        for word in re.finditer(r'\S+', text):
            if chars:
                chars.append(' ');positions.append(previous_end)
            chars.append(word.group().lower())
            positions.extend(range(word.start(), word.end()))
            previous_end = word.end()
        return ''.join(chars), positions
    punctuation = {'‘':"'", '’':"'", '“':'"', '”':'"', '‐':'-', '‑':'-'}
    for index, char in enumerate(text):
        if index in breaks or char in '\u00ad\u200b\u2060\ufeff': continue
        if char == '\u0307' and chars and chars[-1] == 'i': continue
        char = punctuation.get(char, char)
        values = char.lower() if char.isascii() else unicodedata.normalize('NFKD',char).lower().replace('i\u0307','i').replace('ı','i')
        for value in values:
            if value.isspace():
                if chars and chars[-1] != ' ': chars.append(' ');positions.append(index)
            else:
                chars.append(value);positions.append(index)
    if chars and chars[-1] == ' ': chars.pop();positions.pop()
    return ''.join(chars), positions


def citation_surface_occurrences(haystack, needle):
    import unicodedata
    needle = citation_surface_index(needle)[0]
    if not needle: return []
    results, offset = [], 0
    while (offset := haystack.find(needle,offset)) >= 0:
        end = offset+len(needle)
        if (not offset or not (needle[0].isalnum() and haystack[offset-1].isalnum())) and (end == len(haystack) or not ((needle[-1].isalnum() or unicodedata.combining(needle[-1])) and haystack[end].isalnum())):
            results.append((offset,end))
        offset += 1
    return results


# Olumsuzluk tüm parent'a yayılmaz: örneğin ısıtmanın dahil, otoparkın hariç olması ayrı koşullardır.
# Bu denetim açık koşulları karşılaştırır; serbest metnin genel anlamsal doğruluğunu ispatladığını iddia etmez.
def citation_condition_facts(text):
    subjects = {'heating':r'\b(?:heating|chauffage|isitma)\b', 'parking':r'\b(?:parking|otopark\w*)\b',
                'water':r'\b(?:water|eau|su)\b', 'electricity':r'\b(?:electricity|electricite|elektrik)\b',
                'furniture':r'\b(?:furniture|mobilier|mobilya)\b', 'cleaning':r'\b(?:cleaning|nettoyage|temizlik)\b',
                'insurance':r'\b(?:insurance|assurance|sigorta\w*)\b', 'deposit':r'\b(?:depozito\w*|deposit\w*|caution)\b',
                'fee':r'\b(?:fees?|ucret(?:i|ler|leri)?|frais)\b'}
    predicates = [('required',1,r'\b(?:zorunlu\w*|mandatory|required|obligatoire)\b'),
                  ('required',-1,r'\b(?:istege bagli(?:dir)?|optional|facultatif)\b'),
                  ('included',1,r'\b(?:dahil\w*|include[ds]?|inclus\w*|comprend)\b'),
                  ('included',-1,r'\b(?:haric\w*|excluded|exclu\w*)\b'),
                  ('refunded',1,r'\b(?:iade edil\w*|refunded|returned|refundable|rembours\w*)\b')]
    facts = []
    clauses = []
    from evidence_citations._linguistics import semantic_lines
    for sentence in re.split(r';|\n|(?<=[.!?])\s+',citation_fold(semantic_lines(text))):
        count = sum(len(re.findall(pattern,sentence)) for _,_,pattern in predicates)
        clauses.extend(re.split(r'(?<!\d),(?!\d)|\b(?:and|ve|et)\b',sentence) if count > 1 else [sentence])
    for clause in clauses:
        entities = {name for name,pattern in subjects.items() if re.search(pattern,clause)} or {None}
        negative = bool(re.search(r'\b(?:not|never|no|without|sans|pas|degil(?:dir)?|edilmez|gerekmez)\b',clause))
        for predicate,polarity,pattern in predicates:
            if re.search(pattern,clause):
                facts.extend((entity,predicate,-polarity if negative else polarity) for entity in entities)
    return facts


def citation_supported_part(answer, quote):
    # Eksik supports kaydı yalnızca açık değer/alan içeren tek bir alt ifadeden tamamlanır.
    # Başka kaydın kanıtıyla ilgisiz bir alıntıyı doğrulanmış saymak için birleşik sayı kümesi kullanılmaz.
    parts = re.split(r';|(?<!\d),(?!\d)|\b(?:ve|and|et|olup)\b', str(answer))
    valid = [part.strip() for part in parts if (citation_quantity_facts(part) or citation_date_values(part) or citation_fields(part)) and not citation_value_conflict(part,quote)]
    return valid[0] if len(valid) == 1 else None


def citation_quantity_identity(fact):
    # Yalnızca kesin birim dönüşümleri yapılır. Ay-gün ve kur dönüşümü gibi bağlama bağlı tahminler yapılmaz.
    from decimal import Decimal, InvalidOperation
    units = {'year':('calendar-month',12),'month':('calendar-month',1),
             'week':('minute',10080),'day':('minute',1440),'hour':('minute',60),'minute':('minute',1),
             'kg':('g',1000),'g':('g',1),'km':('m',1000),'m':('m',1)}
    unit,multiplier = units.get(fact['unit'],(fact['unit'],1))
    from decimal import localcontext
    try:
        value = Decimal(fact['value'])
        with localcontext() as ctx:
            # Enough precision for the exact product (0.8.0.dev35): rounding to 28 digits could equate
            # two different long amounts.
            import decimal as _decimal
            ctx.prec = max(ctx.prec, len(value.as_tuple().digits) + len(str(multiplier)) + 2)
            ctx.Emax, ctx.Emin = _decimal.MAX_EMAX, _decimal.MIN_EMIN  # exact: no exponent clamping
            return unit, value*multiplier
    except InvalidOperation:
        return fact['unit'],fact['value']


# Aynı alıntıda A/B bina veya T1/T1 bis 2 değerleri birbirine taşınamaz; kimlik tutarla birlikte saklanır.
def citation_entity_anchors(text):
    found = [(m.start(),m.end(),'code:'+m.group()) for m in re.finditer(r'\b[a-z]+\d+(?:\s+bis\s+\d+)?\b',text)]
    for kind,pattern in (('residence',r'residence|yurt'),('building',r'building|bina|block|blok')):
        for match in re.finditer(r'\b(?:'+pattern+r')\s+([a-z](?:\d+)?|\d+[a-z]?)(?!\w)',text):
            found.append((match.start(),match.end(),kind+':'+match.group(1)))
    return sorted(found)


def citation_quantity_values(text):
    return {fact['value'] for fact in citation_quantity_facts(text)}


def citation_value_conflict(answer, quote):
    # Compatibility boolean: absence still blocks verification, not a verdict
    # that the answer is false. The graph exposes the more precise reason.
    return citation_value_issue(answer, quote) is not None


def citation_value_issue(answer, quote, prepared=None):
    from evidence_citations._negation import has_negation
    from evidence_citations._field_prose import field_scope_issue
    scope_issue = field_scope_issue(answer, quote)
    if scope_issue:
        return scope_issue
    # Anlam eşlemesini model bildirir; rakam, tarih, para birimi ve açık alan çelişkileri burada elenir.
    # [D56] Doğrulanmış alan/değer çiftinde akademik yılın / veya – yazımı
    # iki bağımsız sayı/negatif tutar gibi yorumlanmamalı.
    if ":" in answer:
        field = citation_field_evidence(answer, quote)
        if field is not None and field["method"] == "field-academic-year":
            return None
    if {d['value'] for d in citation_date_values(answer)} - {d['value'] for d in citation_date_values(quote)}:
        return 'value_or_condition_conflict'
    from evidence_citations._controlled import controlled_evidence
    typed_proof = controlled_evidence(answer, quote, prepared)
    # A complete equal typed proof binds EVERY quantity in these two exact
    # statements. Only that covered scope is exempt from nearest-anchor
    # guesses. All date, field, condition and negation guards below remain.
    # Partial/unparsed statements use the original quantity checks in full.
    claims, evidence = ([], []) if typed_proof is not None else (
        citation_quantity_facts(answer), citation_quantity_facts(quote))
    missing = None
    for fact in claims:
        compatible = [other for other in evidence if ((citation_quantity_identity(fact) == citation_quantity_identity(other)) if fact['unit'] else fact['value'] == other['value']) and
                      (not fact['role'] or not other['role'] or fact['role'] == other['role']) and
                      (not fact['entity'] or not other['entity'] or fact['entity'] == other['entity']) and
                      fact['qualifier'] == other['qualifier']]
        if not compatible:
            if evidence:
                # An unrelated duration does not contradict an omitted amount.
                # Keep the missing proof insufficient; do not authorize model
                # alignment or skip any value check. Unknown/currency evidence
                # still follows the existing conservative conflict path.
                currencies = {'EUR', 'USD', 'GBP', 'TRY', 'CAD', 'AUD', 'unspecified-pound'}
                if fact['unit'] in currencies and all(
                        other['unit'] is not None and other['unit'] not in currencies
                        for other in evidence):
                    missing = 'quantity_support_missing'
                    continue
                return 'value_or_condition_conflict'
            missing = 'quantity_support_missing'
        elif fact['period'] and not any(fact['period'] == other['period'] for other in compatible):
            if any(other['period'] for other in compatible):
                return 'value_or_condition_conflict'
            missing = 'period_support_missing'
    a, b = citation_normalize(answer), citation_normalize(quote)
    conditions, proof = citation_condition_facts(answer), citation_condition_facts(quote)
    if conditions:
        for subject,predicate,polarity in conditions:
            matches = {value for entity,relation,value in proof if relation == predicate and (subject is None or entity == subject)}
            if not matches:
                return 'condition_support_missing'
            if matches != {polarity}:
                return 'value_or_condition_conflict'
    else:
        negative = r'\b(?:degil(?:dir)?|yok(?:tur)?|edilmez|verilmez|bulunmaz|gerekmez|not|never|sans|pas)\b'
        if has_negation(answer, negative) != has_negation(quote, negative):
            return 'value_or_condition_conflict'
    fields, source_fields = citation_fields(answer), citation_fields(quote)
    if fields & {'birth_date','birth_place','start_date','student_id','passport','email'} and source_fields and not fields.issubset(source_fields):
        return 'value_or_condition_conflict'
    for positive, negative in ((r'\b(?:once|before|avant)\b', r'\b(?:sonra|after|apres)\b'),):
        if (re.search(positive, a) and re.search(negative, b)) or (re.search(negative, a) and re.search(positive, b)):
            return 'value_or_condition_conflict'
    return missing


# KANIT KONUM İNDEKSİ: Parent metni bir kez indekslenir; sayfa geçişleri ve ham karakter aralıkları korunur.
# Tekrarlanan alıntıda ilk eşleşme seçilmez. Yakın bağlam verilmişse o bağlam da PDF üzerinde doğrulanır.
def citation_source_index(source):
    text, segments, cursor = [], [], 0
    for segment in source.get("segments") or []:
        if not isinstance(segment, dict):
            continue
        raw, page = str(segment.get("text", "")), segment.get("page")
        if not raw.strip() or type(page) is not int:
            continue
        text.append(raw)
        segments.append({"page": page, "start": cursor, "end": cursor + len(raw), "text": raw})
        cursor += len(raw) + 1
    raw = "\n".join(text)
    normalized, positions = citation_surface_index(raw)
    return {"raw": raw, "normalized": normalized, "positions": positions, "segments": segments}


def citation_resolve_quote(pdf, indexed, quote, context, page_indexes, requested_page=None, highlight=None):
    context = context or quote
    normalized, positions = indexed["normalized"], indexed["positions"]
    scopes = citation_surface_occurrences(normalized, context)
    targets = citation_surface_occurrences(normalized, quote)
    located = {}
    for left, right in scopes:
        for start, end in targets:
            if not left <= start < end <= right:
                continue
            raw_start, raw_end = positions[start], positions[end - 1] + 1
            context_start, context_end = positions[left], positions[right - 1] + 1
            selected = [segment for segment in indexed["segments"] if segment["start"] < raw_end and segment["end"] > raw_start]
            if not selected or any(b["page"] - a["page"] not in (0, 1) for a,b in zip(selected,selected[1:])):
                continue
            if requested_page is not None and selected[0]["page"] != requested_page:
                continue
            # Aynı sayfadaki parçalar tek kesintisiz alıntı olarak doğrulanır; aradaki ilgisiz satırlar atlanamaz.
            by_page = []
            for segment in selected:
                if by_page and by_page[-1]["page"] == segment["page"]:
                    by_page[-1]["end"] = segment["end"]
                else:
                    by_page.append(dict(segment))
            spans, failed = [], False
            for segment in by_page:
                page = segment["page"]
                if not 1 <= page <= pdf.page_count:
                    failed = True;break
                piece = indexed["raw"][max(raw_start,segment["start"]):min(raw_end,segment["end"])].strip()
                scope = indexed["raw"][max(context_start,segment["start"]):min(context_end,segment["end"])].strip()
                if not piece:
                    continue
                if page not in page_indexes:
                    page_indexes[page] = citation_pdf_index(pdf[page - 1])
                paint = highlight if highlight and len(selected) == 1 else piece
                matches = citation_pdf_matches(pdf[page - 1], paint, scope, page_indexes[page])
                if len(matches) != 1:
                    failed = True;break
                spans.append({"page":page,"quote":paint,"context":scope,"rects":matches[0]["rects"]})
                if matches[0].get("text_order", "position") != "position":
                    spans[-1]["text_order"] = matches[0]["text_order"]
            if failed or not spans:
                continue
            key = tuple((span["page"], tuple(tuple(rect) for rect in span["rects"])) for span in spans)
            located[key] = spans
    return next(iter(located.values())) if len(located) == 1 else []


# KAYNAK DOĞRULAMA: Modelin bildirdiği alıntının gerçekten PDF’de bulunduğunu, doğru parent
# ve sayfaya ait olduğunu, cevapta sayı/koşul/alan çelişkisi taşımadığını kontrol eder.
# Performans için bu doğruluk kontrolleri kapatılmadı; PDF erişimi sıralanmaya devam eder.
def citation_authored_records(answer, sources, raw_answer, document_id, diagnostics=None, prepared=None, page_indexes=None, *, include_rects=False, records=None, outcomes=None, context_check=None, evidence_check=None, quote_resolver=None, literal_quotes=False):
    from evidence_citations import __version__
    structured = records is not None
    records = records if structured else citation_metadata_records(raw_answer)
    current = None
    if outcomes is not None:
        outcomes.update({entry["record_id"]: {"accepted":False,"reasons":[],"location_verified":False,
                         "support_verdict":"unknown","support_basis":"not_evaluated"} for entry in records})
    report = diagnostics if diagnostics is not None else {}
    report.update(engine="citation-v2", library_version=__version__, received=len(records), linked=0, rejected={}, metadata_present=structured or "[[PDF_CITATIONS:" in citation_protocol_mask(raw_answer))
    def reject(reason, count=1):
        report["rejected"][reason] = report["rejected"].get(reason, 0) + count
        if outcomes is not None:
            for outcome in ([current] if current is not None else outcomes.values()):
                outcome["accepted"] = False
                if reason in ("value_or_condition_conflict", "subclaim_value_conflict", "field_value_mismatch"):
                    outcome.update(support_verdict="insufficient", support_basis="deterministic")
                if reason not in outcome["reasons"]:
                    outcome["reasons"].append(reason)
    source_map = {source["parent_id"]: source for source in sources if isinstance(source,dict) and source.get("kind") == "pdf" and source.get("role") == "cited" and type(source.get("parent_id")) is int}
    if not records or not source_map:
        return []
    # Cevaptaki tam metin doğrulanır; bir hücrenin atfı aynı değeri taşıyan başka satıra taşınmaz.
    visible = answer if literal_quotes else citation_gorunur_metin(answer)
    answer_index, _ = citation_surface_index(visible)
    tables = [cells for line in answer.splitlines() if (cells := citation_table_cells(line))]
    state = ui_pdf_registry()
    with state["lock"]:
        document = state["documents"].get(document_id or state["active"])
    if not document:
        reject("document_unavailable",len(records));return []
    try:
        stat = os.stat(document["path"])
        if (document["path"], stat.st_size, stat.st_mtime_ns) != document["signature"]:
            reject("document_changed",len(records));return []
        with fitz.open(document["path"]) as pdf:
            groups, indexes, source_indexes = {}, page_indexes if page_indexes is not None else {}, {}
            for entry in records:
                current = outcomes[entry["record_id"]] if outcomes is not None else None
                citation_check_cancel(prepared)
                parent_id = entry.get("parent_id")
                if type(parent_id) is not int or parent_id not in source_map:
                    reject("parent_not_cited");continue
                claim, quote = entry.get("answer"), entry.get("quote")
                if not isinstance(claim,str) or not isinstance(quote,str) or not 2 <= len(claim) <= 6000 or not 4 <= len(quote) <= 2400:
                    reject("invalid_record");continue
                claim, quote = (claim if literal_quotes else citation_gorunur_metin(claim)).strip(), quote.strip()
                if not claim or not quote:
                    reject("invalid_record");continue
                table_row = entry.get("table_row")
                occurrence = entry.get("occurrence")
                if occurrence is not None and (type(occurrence) is not int or occurrence < 1):
                    reject("invalid_record");continue
                if table_row is not None:
                    if not isinstance(table_row,list) or not 2 <= len(table_row) <= 30 or not all(isinstance(cell,str) for cell in table_row):
                        reject("invalid_table_row");continue
                    row_key = [citation_surface_index(cell)[0] for cell in table_row]
                    matching = [cells for cells in tables if [citation_surface_index(cell)[0] for cell in cells] == row_key]
                    if len(matching) != 1 or citation_surface_index(claim)[0] != citation_surface_index(matching[0][-1])[0]:
                        reject("table_row_not_unique");continue
                    table_row = matching[0]
                    if re.search(r"[A-Za-z]+\d|\d+[A-Za-z]+", table_row[0]) and citation_literal_span(quote,table_row[0]) is None:
                        reject("table_identity_mismatch");continue
                else:
                    matches = citation_surface_occurrences(answer_index,claim)
                    if not matches or (occurrence is not None and (type(occurrence) is not int or not 1 <= occurrence <= len(matches))):
                        reject("answer_anchor_missing");continue
                    if len(matches) > 1 and occurrence is None:
                        reject("answer_anchor_ambiguous");continue
                if entry.get("page") is not None and (type(entry["page"]) is not int or entry["page"] < 1):
                    reject("invalid_record");continue
                supports = entry.get("supports")
                if supports is not None and (not isinstance(supports,str) or not supports.strip() or citation_literal_span(claim,supports) is None):
                    reject("unsupported_anchor");continue
                context = entry.get("context",quote)
                if context is None or context == "":
                    context = quote
                if not isinstance(context,str) or len(context) > 12000 or citation_literal_span(context,quote) is None:
                    reject("invalid_context");continue
                strict_fields = {"birth_date","birth_place","name","email","passport","student_id","start_date","ine_id","campus_france_id","visa_validity","visa_notice","visa_type"}
                exact = ({'quote': quote, 'method': 'literal-source'} if literal_quotes
                         else citation_cached_evidence(prepared, claim, {"text": quote}))
                field_label = citation_fields(claim.split(":", 1)[0]) if ":" in claim else set()
                if ":" in claim and (citation_fields(claim) & strict_fields or field_label & {"academic_year", "program"}) and exact is None and citation_surface_index(claim)[0] != citation_surface_index(quote)[0]:
                    reject("field_value_mismatch");continue
                if parent_id not in source_indexes:
                    source_indexes[parent_id] = citation_cached_source_index(prepared, source_map[parent_id])
                if quote_resolver is not None:
                    spans = quote_resolver(pdf,source_indexes[parent_id],quote,context,indexes,entry.get("page"),exact["quote"] if exact else None,entry)
                else:
                    spans = citation_resolve_quote(pdf,source_indexes[parent_id],quote,context,indexes,entry.get("page"),exact["quote"] if exact else None)
                if not spans:
                    reject("quote_location_unresolved");continue
                if current is not None:
                    current["location_verified"] = True
                # Geometry must succeed before context may use table semantics.
                # Failed evidence never reaches the table-aware context path.
                if evidence_check is not None:
                    verdict, basis, reason = evidence_check(entry, spans, indexes, pdf)
                    if reason:
                        if current is not None:
                            current.update(support_verdict=verdict, support_basis=basis)
                        reject(reason);continue
                if context_check is not None:
                    verdict, basis, reason = context_check(entry, spans, indexes)
                    if current is not None:
                        current.update(support_verdict=verdict, support_basis=basis)
                    if reason:
                        reject(reason);continue
                # Koordinat yalnızca parent'ın kayıtlı sayfa metnindeki gerçek alıntıdan çıkarılır.
                # Kısa alanların vurgusu, mevcut motorun doğum tarihi/yer kontrollerini kullanır.
                for span in spans:
                    span["parent_id"] = parent_id
                key = (claim,tuple(table_row or []),occurrence)
                groups.setdefault(key,[]).append({"answer":claim,"table_row":table_row,"occurrence":occurrence,"supports":supports,"parent_id":parent_id,"evidence":quote,"spans":spans,"record_id":entry.get("record_id")})
            results, seen = [], {}
            for group in groups.values():
                citation_check_cancel(prepared)
                # Birleşik bir iddia iki pasajdan desteklenebilir; değerler yalnızca konumu doğrulanmış kanıtlarda aranır.
                combined = "\n".join(row["evidence"] for row in group)
                claim = group[0]["answer"]
                # Tablo yalnızca fiyat hücresinden ibaret değildir: oda sayısı ve diğer hücreler de kanıtla karşılaştırılır.
                full_claim = " | ".join(group[0]["table_row"]) if group[0]["table_row"] else claim
                incomplete = False if literal_quotes else citation_cached(prepared, ("conflict", full_claim, combined), lambda: citation_value_conflict(full_claim, combined))
                for row in group:
                    current = outcomes[row["record_id"]] if outcomes is not None else None
                    if incomplete and (not row["supports"] or row["table_row"]):
                        reject("value_or_condition_conflict");continue
                    if not literal_quotes and row["supports"] and citation_cached(prepared, ("conflict", row["supports"], row["evidence"]), lambda: citation_value_conflict(row["supports"], row["evidence"])):
                        reject("subclaim_value_conflict");continue
                    if not literal_quotes and not row["supports"] and citation_cached(prepared, ("conflict", full_claim, row["evidence"]), lambda: citation_value_conflict(full_claim, row["evidence"])):
                        support = citation_supported_part(claim,row["evidence"]) if not row["table_row"] else None
                        if not support:
                            reject("subclaim_value_conflict");continue
                        row["supports"] = support
                    first = row["spans"][0]
                    key = (claim,tuple(row["table_row"] or []),row["occurrence"],row["parent_id"],row["supports"],tuple((span["page"],span["quote"],span["context"]) for span in row["spans"]))
                    if current is not None:
                        current["accepted"] = True
                    if key in seen:
                        if outcomes is not None:
                            seen[key]["record_ids"].append(row["record_id"])
                        continue
                    results.append({"answer":claim,"table_row":row["table_row"],"occurrence":row["occurrence"],"supports":row["supports"],"parent_id":row["parent_id"],"quote":first["quote"],"context":first["context"],"page":first["page"],"spans":[{key:value for key,value in span.items() if include_rects or key != "rects"} for span in row["spans"]],"verified":True,"location_verified":True,"engine":"citation-v2","method":"model-cited-quote"})
                    seen[key] = results[-1]
                    if current is not None:
                        results[-1].update(record_ids=[row["record_id"]],
                            support_verdict=current["support_verdict"], support_basis=current["support_basis"],
                            verified=current["support_verdict"] == "supports", accepted=True)
            report["linked"] = len(results)
            return results
    except (OSError,ValueError,RuntimeError):
        citation_check_cancel(prepared)
        current = None
        if outcomes is not None:
            for outcome in outcomes.values():
                outcome.update(location_verified=False, support_verdict="unknown", support_basis="not_evaluated")
        reject("document_read_error",len(records) if outcomes is not None else 1);return []


def citation_normalize(text):
    import unicodedata
    text = unicodedata.normalize("NFKD", str(text or "").replace("ı", "i").casefold())
    return re.sub(r"\s+", " ", "".join(c if c.isalnum() else " " for c in text if not unicodedata.combining(c))).strip()


def citation_date_values(text):
    from datetime import date
    months = "ocak january janvier|subat february fevrier|mart march mars|nisan april avril|mayis may mai|haziran june juin|temmuz july juillet|agustos august aout|eylul september septembre|ekim october octobre|kasim november novembre|aralik december decembre".split("|")
    lookup = {word: number for number, words in enumerate(months, 1) for word in words.split()}
    results = []
    patterns = [(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", "ymd"),
                (r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?!\d)", "dmy"),
                (r"(?<!\w)(\d{1,2})(?:st|nd|rd|th|er)?\s+([A-Za-zÇĞİÖŞÜçğıöşüéûôèàâ]+)\s+(\d{4})(?!\d)", "named"),
                (r"(?<!\w)([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?[,]?\s+(\d{4})(?!\d)", "named_mdy")]
    for pattern, order in patterns:
        for match in re.finditer(pattern, str(text or "")):
            a, b, c = match.groups()
            if order == "named_mdy":
                a,b = b,a
            try:
                year, month, day = (int(a), int(b), int(c)) if order == "ymd" else (int(c), lookup[citation_normalize(b)] if order in ("named","named_mdy") else int(b), int(a))
                value = date(year, month, day).isoformat()
            except (ValueError, KeyError):
                continue
            results.append({"value": value, "raw": match.group(), "start": match.start(), "end": match.end()})
    return results


def citation_fields(text):
    normalized = citation_normalize(text)
    from evidence_citations._field_labels import SOURCE_PATTERNS
    result = {name for name, pattern in SOURCE_PATTERNS.items() if pattern.search(normalized)}
    if re.search(r"dogum tarihi ve yeri|date et lieu de naissance", normalized):
        result.update(("birth_date", "birth_place"))
    return result


def citation_field_rows(text):
    from evidence_citations._academic import compact_field_row
    # [D56] PDF'de etiket ve değer ayrı satırlarda olabilir. Yalnız bitişik
    # etiket/değer çiftini birleştir; komşu alanın değerini ödünç alma.
    lines = str(text or "").splitlines(keepends=True)
    rows, cursor, index = [], 0, 0
    while index < len(lines):
        raw = lines[index]
        clean = raw.strip()
        label, separator, value = clean.partition(":")
        if not separator:
            compact = compact_field_row(clean, citation_normalize)
            if compact is not None:
                label, value = compact
                separator = " "
        fields = citation_fields(label)
        label_only = bool(fields and not value.strip() and len(label.split()) <= 9
                          and not re.search(r"\d|[.!?]", label))
        if fields and (separator or label_only):
            end = cursor + len(raw.rstrip())
            consumed = 1
            if not value.strip() and index + 1 < len(lines):
                following = lines[index + 1].strip()
                next_label, next_colon, _ = following.partition(":")
                next_fields = citation_fields(next_label)
                if following and not (next_fields and (next_colon or len(following.split()) <= 9)):
                    value = following
                    end = cursor + len(raw) + len(lines[index + 1].rstrip())
                    consumed = 2
            if value.strip():
                rows.append({"fields": fields, "label": label.strip(), "value": value.strip(),
                             "text": str(text)[cursor:end].strip(), "start": cursor, "end": end})
            cursor += sum(len(line) for line in lines[index:index + consumed])
            index += consumed
        else:
            cursor += len(raw)
            index += 1
    return rows


def citation_name_role(label):
    label = citation_normalize(label)
    if re.fullmatch(r"nom|soyadi|soyad|surname|last name|family name", label):
        return "family"
    if re.fullmatch(r"prenom|prenoms|first name|given names?|on ad|ilk adi", label):
        return "given"
    return "full"


def citation_source_units(text):
    units = citation_units(text)
    rows = citation_field_rows(text)
    units.extend(row["text"] for row in rows)
    # Ayrı Nom / Prénom alanlarından tam ad: sırayı etiket belirler, token tahmini yapılmaz.
    for first, second in zip(rows, rows[1:]):
        roles = {citation_name_role(row["label"]) for row in (first, second)}
        if first["fields"] == second["fields"] == {"name"} and roles == {"given", "family"} and not str(text)[first["end"]:second["start"]].strip():
            units.append(str(text)[first["start"]:second["end"]].strip())
    return list(dict.fromkeys(units))


def citation_field_evidence(answer, text, rows=None):
    from evidence_citations._negation import has_negation
    from evidence_citations._field_labels import SCOPED_FIELDS, labels_match
    answer = citation_gorunur_metin(answer)
    if ":" not in answer:
        return None
    label, value = answer.split(":", 1)
    fields = citation_fields(label)
    value = value.strip().rstrip(".!?")
    if not fields or not value:
        return None
    rows = citation_field_rows(text) if rows is None else rows
    found = []
    for row in rows:
        if not fields.issubset(row["fields"]):
            continue
        if any(not labels_match(kind, label, row['label'], citation_normalize)
               for kind in fields & SCOPED_FIELDS):
            continue
        source_value = row["value"]
        negative = r"\b(?:not|never|no|degil|yok|yoktur|olmaz|cannot|without|sans|pas|interdit)\b"
        if has_negation(value, negative) != has_negation(source_value, negative):
            continue
        if fields == {"name"}:
            role = citation_name_role(label)
            if role != "full" and role != citation_name_role(row["label"]):
                continue
            if citation_normalize(value) == citation_normalize(source_value):
                found.append({"quote": source_value, "context": row["text"], "method": "field-name"})
            continue
        if fields == {"birth_date", "birth_place"}:
            if citation_surface_index(value)[0] == citation_surface_index(source_value.rstrip(".!?"))[0]:
                found.append({"quote": source_value.rstrip(".!?"), "context": row["text"], "method": "field-birth-combined"})
            continue
        dates, source_dates = citation_date_values(value), citation_date_values(source_value)
        if dates:
            # "14 Eylül" iddiası "14 Eylül'den önce/sonra" alanıyla doğrulanmaz.
            direction = r"\b(?:before|after|once|sonra|avant|apres)\b"
            if bool(re.search(direction, citation_normalize(value))) != bool(re.search(direction, citation_normalize(source_value))):
                continue
            remainder = value
            for date in dates:
                remainder = remainder.replace(date["raw"], " ")
            connector = citation_normalize(remainder)
            source_remainder = source_value
            for date in source_dates:
                source_remainder = source_remainder.replace(date["raw"], " ")
            source_connector = citation_normalize(source_remainder)
            source_single = not source_connector
            if fields == {"birth_date"} and row["fields"] == {"birth_date", "birth_place"} and len(source_dates) == 1:
                date = source_dates[0]
                tail = source_value[date["end"]:]
                qualified = r'\b(?:if|unless|only|before|after|approximately|about|or|eger|sadece|yalnizca|once|sonra|yaklasik|veya|si|avant|apres|environ|ou)\b'
                source_single = (not source_value[:date["start"]].strip()
                    and re.fullmatch(r'\s*,\s*[^\d,:;.!?]{1,80}[.]?', tail) is not None
                    and not re.search(qualified, citation_normalize(tail)))
            single = len(dates) == len(source_dates) == 1 and not connector and source_single
            interval = (fields == {"visa_validity"} and len(dates) == len(source_dates) == 2
                        and connector in ("", "ile", "ila", "to", "until", "au", "arasinda", "arasi")
                        and source_connector in ("", "ile", "ila", "to", "until", "au", "arasinda", "arasi")
                        and dates[0]["value"] <= dates[1]["value"])
            if (single or interval) and [d["value"] for d in dates] == [d["value"] for d in source_dates]:
                found.append({"quote": source_value[source_dates[0]["start"]:source_dates[-1]["end"]],
                              "context": row["text"], "method": "field-date-range" if interval else "field-date"})
            continue
        if fields == {"academic_year"}:
            from evidence_citations._academic import academic_year_value
            left, right = academic_year_value(value, citation_fold), academic_year_value(source_value, citation_fold)
            if left is not None and left == right:
                found.append({"quote": source_value, "context": row["text"], "method": "field-academic-year"})
            continue
        # Bir kimliği veya statüyü daha uzun/koşullu bir değerin içinden seçme.
        equal_value = citation_surface_index(value)[0] == citation_surface_index(source_value.rstrip(".!?"))[0]
        quote = citation_literal_span(source_value, value) if equal_value else None
        if quote is None and fields == {"visa_type"}:
            quote = citation_field_value_span(source_value, value)
        if quote:
            found.append({"quote": quote, "context": row["text"], "method": "field-value"})
    if fields == {"name"} and citation_name_role(label) == "full":
        for first, second in zip(rows, rows[1:]):
            if first["fields"] != {"name"} or second["fields"] != {"name"} or str(text)[first["end"]:second["start"]].strip():
                continue
            pair = {citation_name_role(row["label"]): row["value"] for row in (first, second)}
            if set(pair) == {"given", "family"} and citation_normalize(value) == citation_normalize(pair["given"] + " " + pair["family"]):
                quote = str(text)[first["start"]:second["end"]].strip()
                found.append({"quote": quote, "context": quote, "method": "field-full-name"})
    return found[0] if len(found) == 1 else None


def citation_units(text):
    from evidence_citations._linguistics import sentences, ends_sentence
    # Kısa liste/alan cevapları da adaydır. Komşu alanlar (doğum, e-posta vb.) birleştirilmez.
    blocks, pending = [], []
    pending_boundary = False
    fence = None
    def flush():
        nonlocal pending_boundary
        if pending:
            blocks.append((" ".join(pending), pending_boundary));pending.clear()
        pending_boundary = False
    for raw in str(text or "").splitlines():
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})",raw)
        if marker:
            flush()
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence is not None:
            continue
        clean = citation_gorunur_metin(raw).strip().lstrip("• ")
        item_boundary = bool(re.match(r"^\s*(?:[-*+•]|\d+[.)])\s|^\s{0,3}#{1,6}\s", raw))
        boundary = item_boundary or ":" in clean or not clean
        if boundary:
            flush()
        if clean:
            if not pending:
                pending_boundary = item_boundary
            pending.append(clean)
        if boundary or ends_sentence(clean):
            flush()
    flush()
    joined = []
    for block, item_boundary in blocks:
        if not item_boundary and joined and not joined[-1][0].endswith((".", "!", "?", ":")) and ":" not in joined[-1][0] and ":" not in block and block[:1].islower():
            joined[-1] = (joined[-1][0] + " " + block, joined[-1][1])
        else:
            joined.append((block, item_boundary))
    result = []
    for block, item_boundary in joined:
        for part in sentences(block):
            normalized = citation_normalize(part)
            if len(normalized) >= 3 or (item_boundary and normalized):
                result.append(part.strip())
    return result


def citation_text_index(text):
    import unicodedata
    # Normalizasyonun konum haritası ham PDF metnindeki doğru karakter aralığını korur.
    text = str(text or "")
    chars, positions = [], []
    # PDF satır sonunda bölünmüş sözcükler birleştirilir; rakam aralıklarındaki tire korunur.
    breaks = {index for match in re.finditer(r"(?<=[^\W\d_])-\s*\r?\n\s*(?=[^\W\d_])", text) for index in range(match.start(),match.end())}
    for index, char in enumerate(text):
        if index in breaks or char == "\u00ad":
            continue
        for value in unicodedata.normalize("NFKD", char.replace("ı", "i").casefold()):
            if unicodedata.combining(value):
                continue
            if value.isalnum():
                chars.append(value);positions.append(index)
            elif chars and chars[-1] != " ":
                chars.append(" ");positions.append(index)
    if chars and chars[-1] == " ":
        chars.pop();positions.pop()
    return "".join(chars), positions


def citation_occurrences(haystack, needle):
    needle = citation_text_index(needle)[0]
    results, start = [], 0
    if not needle:
        return results
    while True:
        start = haystack.find(needle, start)
        if start < 0:
            break
        end = start + len(needle)
        if (not start or haystack[start - 1] == " ") and (end == len(haystack) or haystack[end] == " "):
            results.append((start, end))
        start += 1
    return results


def citation_literal_span(text, needle):
    haystack, positions = citation_surface_index(text)
    occurrences = citation_surface_occurrences(haystack,needle)
    if not occurrences: return None
    start,end = occurrences[0]
    return str(text)[positions[start]:positions[end-1]+1]


# ALAN DEĞERİ EŞLEŞMESİ: Açıklama — kod ile Açıklama (kod) aynı parçaları taşıyabilir.
# Sadece parça ayraçları esnetilir; açıklama ve kodun tüm karakterleri aynı alanda, aynı sırada doğrulanır.
# Kimlik içindeki tire, nokta veya eğik çizgi değiştirilmez; eksik açıklama doğru kodla örtülemez.
def citation_field_value_span(text, value):
    parts = [part.strip() for part in re.split(r'\s+[—–]\s+|\s*\(\s*|\s*\)\s*',value) if part.strip()]
    if len(parts) < 2:
        return None
    haystack,positions = citation_surface_index(text)
    spans, cursor = [], 0
    for part in parts:
        matches = [(start,end) for start,end in citation_surface_occurrences(haystack,part) if start >= cursor]
        if len(matches) != 1:
            return None
        start,end = matches[0]
        gap = haystack[cursor:start]
        if gap.strip(' \t\n()—–-'):
            return None
        spans.append((start,end));cursor=end
    if haystack[cursor:].strip(' \t\n()—–-.!?'):
        return None
    return text[positions[spans[0][0]]:positions[spans[-1][1]-1]+1]


def citation_evidence(answer, candidate, prepared=None):
    from evidence_citations._negation import has_negation
    from evidence_citations._field_prose import prose_evidence
    text = candidate["text"]
    prose = prose_evidence(answer, text)
    if prose is not None:
        return prose
    # Kısa alanların eşlemesi uzun cümle veya dört kelime koşuluna takılmaz.
    # Değer doğru olsa bile yanlış alan etiketinden kanıt üretilmez.
    if ":" in answer and citation_fields(answer.split(":", 1)[0]):
        rows = citation_cached(prepared, ("field_rows", text), lambda: citation_field_rows(text))
        return citation_field_evidence(answer, text, rows)
    left = citation_cached(prepared, ("profile", answer), lambda: citation_text_profile(answer))
    right = citation_cached(prepared, ("profile", text), lambda: citation_text_profile(text))
    a, b = left["normalized"], right["normalized"]
    fields, source_fields = left["fields"], right["fields"]
    if fields and not fields.issubset(source_fields):
        return None
    dates, source_dates = left["dates"], right["dates"]
    if {d["value"] for d in dates} - {d["value"] for d in source_dates}:
        return None
    from evidence_citations._controlled import controlled_evidence
    controlled = controlled_evidence(answer, text, prepared)
    if left["numbers"] - right["numbers"] and controlled is None:
        return None
    negative = r"\b(?:not|never|no|degil|yok|yoktur|olmaz|cannot|without|sans|pas|interdit)\b"
    if has_negation(answer, negative) != has_negation(text, negative):
        return None
    for left, right in (("before", "after"), ("once", "sonra"), ("avant", "apres")):
        if (re.search(r"\b"+left+r"\b", a) and re.search(r"\b"+right+r"\b", b)) or (re.search(r"\b"+right+r"\b", a) and re.search(r"\b"+left+r"\b", b)):
            return None
    if fields and ":" in answer:
        value = answer.split(":", 1)[1].strip().rstrip(".!?")
        if not value:
            return None
        source_value = text.split(":", 1)[1] if ":" in text else text
        # "1 Temmuz 2004" ile "01/07/2004" aynı değer; farklı tarihler kanıt sayılmaz.
        if dates:
            source_dates = citation_date_values(source_value)
            # Vize geçerliliği iki uçlu bir aralıktır; tarihlerin sırası ve aynı alandaki konumu korunur.
            if fields == {"visa_validity"} and len(dates) == len(source_dates) == 2:
                remaining = value
                for date in citation_date_values(value):
                    remaining = remaining.replace(date["raw"], " ")
                connector = citation_normalize(remaining)
                if [d["value"] for d in dates] == [d["value"] for d in source_dates] and dates[0]["value"] <= dates[1]["value"] and connector in ("", "ile", "ila", "to", "until", "au", "arasinda", "arasi"):
                    quote = source_value[source_dates[0]["start"]:source_dates[-1]["end"]]
                    return {"quote": quote, "method": "field-date-range"}
                return None
            if len({d["value"] for d in source_dates}) != 1 or dates[0]["value"] != source_dates[0]["value"]:
                return None
            remainder = value
            for date in citation_date_values(value):
                remainder = remainder.replace(date["raw"], " ")
            if citation_normalize(remainder):
                return None
            if len({d["value"] for d in dates}) != 1:
                return None
            quote = next(d["raw"] for d in source_dates if d["value"] == dates[0]["value"])
            return {"quote": quote, "method": "field-date"}
        quote = citation_literal_span(source_value, value)
        if quote is None and fields == {"visa_type"}:
            quote = citation_field_value_span(source_value,value)
        if quote:
            return {"quote": quote, "method": "field-value"}
        return None
    needle = answer.strip().strip('“”"')
    quote = citation_literal_span(text, needle)
    # Only a final declarative full stop is optional, never a question mark,
    # ellipsis or arbitrary punctuation. The same complete-tail check below
    # still applies; dropping the period cannot turn a prefix into proof.
    if quote is None and needle.endswith('.') and not needle.endswith('..'):
        quote = citation_literal_span(text, needle[:-1])
    if quote and len(a.split()) >= 4:
        # A literal prefix can omit an essential condition/forecast/denial.
        # Check the actual support span inside the full supplied evidence;
        # later source/PDF checks independently guard cropped quote context.
        from evidence_citations._context import context_guard
        surface = citation_surface_index(text)[0]
        targets = citation_surface_occurrences(surface, quote)
        if targets and all(context_guard(surface, start, end, complete_end=True)[0] == 'supports'
                           for start, end in targets):
            return {"quote": quote, "method": "exact"}
        return None
    if controlled is not None:
        return controlled
    # Serbest bir parafrazın anlamı yalnızca embedding benzerliğiyle doğrulanamaz.
    # Böyle bir durumda genel Kaynaklar paneli korunur; cümleye kesin atıf eklenmez.
    return None


def runtime_semantik_citationlar(cevap_metni, kaynaklar, esik=0.74, document_id=None, raw_answer=None, diagnostics=None, prepared=None):
    # Yalnızca Luna'nın gerçekten kullandığını bildirdiği parent'lar aday havuzuna girer.
    # Eski çağrılarla uyumluluk için esik parametresi korunur; benzerlik eşiği artık kanıt kabul edilmez.
    prepared = prepared if prepared is not None else citation_prepare_context()
    started = time.perf_counter()
    citation_check_cancel(prepared)
    sources = [s for s in (kaynaklar or []) if isinstance(s,dict) and s.get("kind") == "pdf" and s.get("role") == "cited" and type(s.get("parent_id")) is int]
    state = ui_pdf_registry()
    with state["lock"]:
        document = state["documents"].get(document_id or state["active"])
    effective_id = document["id"] if document else document_id
    # Glyph indeksleri iki doğrulama yolunda paylaşılır; bu çağrının dışına taşınmaz.
    page_indexes = {}
    authored = citation_authored_records(cevap_metni, sources, raw_answer, effective_id, diagnostics, prepared, page_indexes)
    authored_keys = {citation_normalize(row["answer"]) for row in authored if not row.get("table_row")}
    all_answers = citation_units(cevap_metni)
    answers = [answer for answer in all_answers if citation_normalize(answer) not in authored_keys]
    candidates = citation_candidates(sources, prepared) if answers else []
    results = []
    if not document:
        return []
    try:
        def signature():
            stat = os.stat(document["path"])
            return document["path"], stat.st_size, stat.st_mtime_ns
        if signature() != document["signature"]:
            return []
        if answers and candidates:
            location_cache = {}
            fallback_rejected = {"no_evidence": 0, "ambiguous_location": 0, "location_unresolved": 0}
            with fitz.open(document["path"]) as pdf:
                for answer in answers:
                    citation_check_cancel(prepared)
                    valid = []
                    for candidate in candidates:
                        evidence = citation_cached_evidence(prepared, answer, candidate)
                        if evidence:
                            valid.append((candidate, evidence))
                    if not valid:
                        fallback_rejected["no_evidence"] += 1
                        continue
                    # [D56] Örtüşen parent'lar aynı PDF satırını tekrar getirebilir.
                    # Metin/parent farkı yerine doğrulanmış sayfa koordinatını tekilleştir.
                    locations = {}
                    for candidate, proof in valid:
                        citation_check_cancel(prepared)
                        number = candidate["page"]
                        if type(number) is not int or not 1 <= number <= pdf.page_count:
                            continue
                        context = proof.get("context") or candidate["text"]
                        key = (number, proof["quote"], context)
                        if key not in location_cache:
                            if number not in page_indexes:
                                page_indexes[number] = citation_pdf_index(pdf[number - 1])
                            location_cache[key] = citation_pdf_matches(pdf[number - 1], proof["quote"], context, page_indexes[number])
                        matches = location_cache[key]
                        if len(matches) == 1:
                            location = (number, tuple(tuple(rect) for rect in matches[0]["rects"]))
                            previous = locations.get(location)
                            if previous is None or len(context) < len(previous[2]):
                                locations[location] = (candidate, proof, context)
                    if len(locations) != 1:
                        fallback_rejected["ambiguous_location" if locations else "location_unresolved"] += 1
                        continue
                    best, evidence, context = next(iter(locations.values()))
                    results.append({"answer": answer, "parent_id": best["parent_id"], "quote": evidence["quote"], "context": context, "page": best["page"], "verified": True, "engine": "citation-v1", "method": evidence["method"]})
            if diagnostics is not None:
                diagnostics["fallback_rejected"] = fallback_rejected
        citation_check_cancel(prepared)
        if signature() != document["signature"]:
            return []
        linked = authored + results
        if diagnostics is not None:
            with prepared["lock"]:
                diagnostics.update(linked=len(linked), exact=len(results), skipped_linked_units=len(all_answers)-len(answers),
                    finalize_ms=round((time.perf_counter()-started)*1000, 2), prepare_ms=round(prepared["worker_ms"], 2),
                    prepare_snapshots=prepared["snapshots"], cache_hits=prepared["hits"], cache_misses=prepared["misses"])
        return linked
    except (OSError, ValueError, RuntimeError):
        citation_check_cancel(prepared)
        return []


# PDF KONUM MOTORU: Glyph/karakter koordinatları kullanılır; aynı satırdaki komşu alan boyanmaz.
# Birden fazla olası konum varsa rastgele ilk eşleşme seçilmez. Konum yoksa vurgu da yoktur.
def citation_pdf_index(page):
    # İndeks yalnızca bu istek içinde paylaşılır; PDF içeriği kalıcı/global önbelleğe alınmaz.
    from evidence_citations._pdf_text import build_index
    return build_index(page, citation_surface_index, fitz)


def citation_pdf_matches(page, quote, context="", index=None):
    from evidence_citations._pdf_text import find_matches
    index = index if index is not None else citation_pdf_index(page)
    return find_matches(page, quote, context, index, citation_surface_occurrences, fitz)
