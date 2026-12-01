"""Shared claim/source field labels; explicit qualifiers remain part of identity.

Recognition only proposes candidates. Values, context and physical PDF positions
must still pass the existing verification pipeline.
"""
import re

# These fields otherwise lose meaningful prefixes such as "visa", "employment"
# or "father" when only an inner keyword and its scalar value are compared.
SCOPED_FIELDS = frozenset({'duration', 'start_date', 'end_date', 'birth_date', 'birth_place'})

PROSE_LABELS = {
    'birth_date':r'dogum tarihi|date of birth|birth date',
    'birth_place':r'dogum yeri|place of birth|birthplace',
    'start_date':r'egitim baslangic tarihi|egitim baslangici|egitime baslama tarihi|course start date|study start date',
    'duration':r'hareketlilik suresi|degisim suresi|exchange duration',
    'student_id':r'ogrenci numarasi|ogrenci no|student number|student id|student no',
    'email':r'(?:ogrenci )?e posta(?: adresi)?|email(?: address)?',
    'program':r'kayitli (?:programi?|bolumu?|alani?)|registered program(?:me)?',
    'status':r'kayit statusu|ogrenci statusu|student status',
}

SOURCE_LABELS = {
        "birth_date": r"dogum tarihi|date of birth|birth date|date de naissance|born on",
        "birth_place": r"dogum yeri|lieu de naissance|place of birth|birthplace|born in",
        "name": r"adi soyadi|ad soyad|isim soyisim|nom (?:et )?prenom|prenom (?:et )?nom|full name|first name|given names?|last name|family name|surname|soyadi|soyad|on ad|ilk adi|adi|ad|isim|nom|prenom",
        "email": r"e posta|email|e mail|courriel",
        "student_id": r"ogrenci numarasi|ogrenci no|student number|student id|student no|(?:numero|n|no) (?:d )?etudiant|numero pegas[eé]|identifiant (?:insa|etudiant)",
        "ine_id": r"ine(?: numarasi)?|ulusal ogrenci kimligi|identifiant national etudiant|national student identifier",
        "campus_france_id": r"campus france (?:dosya(?: numarasi)?|file(?: number)?|numero(?: de dossier)?)|numero (?:de dossier )?campus france",
        "visa_type": r"vize turu|visa type|type de visa",
        "visa_validity": r"vize gecerlilik(?: tarih(?:ler)?i)?|vize gecerliligi|visa validity|validite (?:du |de )?visa",
        "visa_notice": r"vize uzerindeki (?:onemli )?ibare|vizedeki (?:onemli )?ibare|visa (?:endorsement|annotation)|mention(?:s)? (?:du |de )?visa",
        "passport": r"pasaport numarasi|passport number|numero de passeport",
        "start_date": r"egitime baslama tarihi|egitim baslangici?|study start|start date|date de debut|debut (?:des etudes|des cours|de formation)|rentree universitaire",
        "end_date": r"bitis tarihi|egitim bitisi|end date|study end|date de fin|fin (?:des etudes|des cours|de formation)",
        "academic_year": r"periode universitaire|akademik yil(?:i)?|egitim(?: ogretim)? yili|kayit (?:donemi|yili)|academic (?:year|session)|registration (?:year|period)|annee (?:universitaire|academique|scolaire)",
        "status": r"ogrenci statusu|kayit statusu|student status|registration status|statut (?:d )?etudiant|statut",
        "program": r"^bolumu$|(?:daki|deki) bolumu$|kayitli (?:bolum|program|alan)|(?:ogrenim|egitim) alani|field of study|domaine d etudes|programi|program|programme|department|formation",
        "institution": r"egitim kurumu|institution|universite",
        "duration": r"degisim suresi|duration|duree",
    }

SOURCE_PATTERNS = {
    kind: re.compile(r'\b(?:' + pattern +
                     ('|' + PROSE_LABELS[kind] if kind in PROSE_LABELS else '') + r')\b')
    for kind, pattern in SOURCE_LABELS.items()
}


def labels_match(kind, left, right, normalize):
    """Keep qualified labels distinct; preserve unqualified legacy field aliases."""
    def identity(label):
        value = normalize(label)
        if kind in ('birth_date', 'birth_place') and re.fullmatch(
                r'dogum tarihi ve yeri|date et lieu de naissance', value):
            return kind
        return kind if SOURCE_PATTERNS[kind].fullmatch(value) else value
    return identity(left) == identity(right)
