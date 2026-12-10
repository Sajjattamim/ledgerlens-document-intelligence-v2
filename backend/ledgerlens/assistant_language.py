"""Local intent fallback and operator-facing copy. Source names and extracted values are never translated."""

import re

# Each row has the same order as the language picker. Only server-owned strings are formatted.
_LANG = ("en", "bn", "es", "fr")
_TEXT = {
    "queue": (
        "Documents: {total}. Queued: {queued}; processing: {processing}; completed: {completed}; failed: {failed}. Flagged for review: {needs_review}.",
        "মোট নথি: {total}। অপেক্ষায়: {queued}; প্রক্রিয়াধীন: {processing}; সম্পন্ন: {completed}; ব্যর্থ: {failed}। পর্যালোচনার জন্য চিহ্নিত: {needs_review}।",
        "Documentos: {total}. En cola: {queued}; en proceso: {processing}; completados: {completed}; fallidos: {failed}. Marcados para revisión: {needs_review}.",
        "Documents : {total}. En attente : {queued} ; en cours : {processing} ; terminés : {completed} ; en échec : {failed}. À vérifier : {needs_review}.",
    ),
    "review": (
        "Flagged for review: {count}. Select a source to inspect it.",
        "পর্যালোচনার জন্য চিহ্নিত নথি: {count}। দেখতে একটি উৎস বেছে নিন।",
        "Documentos marcados para revisión: {count}. Selecciona una fuente para consultarla.",
        "Documents à vérifier : {count}. Sélectionnez une source pour la consulter.",
    ),
    "document": (
        "Document status: {status}. Invoice records: {count}.",
        "নথির অবস্থা: {status}। চালানের সংখ্যা: {count}।",
        "Estado del documento: {status}. Facturas: {count}.",
        "Statut du document : {status}. Factures : {count}.",
    ),
    "queued": ("queued", "অপেক্ষায়", "en cola", "en attente"),
    "processing": ("processing", "প্রক্রিয়াধীন", "en proceso", "en cours"),
    "completed": ("completed", "সম্পন্ন", "completado", "terminé"),
    "failed": ("failed", "ব্যর্থ", "fallido", "en échec"),
    "select": (
        "Open a document and choose This document. I won’t guess which record you mean.",
        "একটি নথি খুলে This document বেছে নিন। অনুমান করে কোনো রেকর্ড বেছে নেওয়া হবে না।",
        "Abre un documento y elige This document. No adivinaré a qué registro te refieres.",
        "Ouvrez un document et choisissez This document. Je ne choisirai pas un dossier à votre place.",
    ),
    "lookup": (
        "Matching filenames shown: {count} (up to six).",
        "মিলেছে এমন ফাইলের নাম দেখানো হয়েছে: {count} (সর্বোচ্চ ছয়টি)।",
        "Nombres de archivo encontrados: {count} (hasta seis).",
        "Noms de fichiers affichés : {count} (six au maximum).",
    ),
    "phrase": (
        "Use ‘find: filename’ to look up a document.",
        "নথি খুঁজতে লিখুন ‘খুঁজুন: ফাইলের নাম’।",
        "Escribe «buscar: nombre» para encontrar un documento.",
        "Saisissez «chercher: nom» pour retrouver un document.",
    ),
    "correction": (
        "Choose the record and field, enter the source value and give a reason. Preparing a correction does not save it.",
        "রেকর্ড ও ক্ষেত্র বেছে নিয়ে উৎসের মান এবং কারণ লিখুন। প্রস্তাব তৈরি করলেই সংশোধন সংরক্ষিত হয় না।",
        "Elige el registro y el campo, indica el valor de la fuente y el motivo. Preparar una corrección no la guarda.",
        "Choisissez la facture et le champ, puis indiquez la valeur source et le motif. Préparer la correction ne l’enregistre pas.",
    ),
    "retry": (
        "Only a failed document can be queued again. Review the proposed retry before confirming.",
        "শুধু ব্যর্থ নথি পুনরায় সারিতে পাঠানো যায়। নিশ্চিত করার আগে প্রস্তাবটি যাচাই করুন।",
        "Solo se puede reintentar un documento fallido. Revisa la propuesta antes de confirmarla.",
        "Seul un document en échec peut être remis en file. Vérifiez la proposition avant de la confirmer.",
    ),
    "help": (
        "I can count documents, list review flags, find a filename, or inspect a selected document. Corrections and retries need a separate review.",
        "নথি গণনা, পর্যালোচনার তালিকা, ফাইল খোঁজা বা নির্বাচিত নথির অবস্থা দেখতে সাহায্য করতে পারি। সংশোধন বা পুনঃচেষ্টার জন্য আলাদা অনুমোদন লাগে।",
        "Puedo contar documentos, listar los pendientes de revisión, buscar un archivo o consultar un documento. Las correcciones y los reintentos requieren confirmación aparte.",
        "Je peux compter les documents, lister ceux à vérifier, chercher un fichier ou consulter un document. Les corrections et les relances nécessitent une confirmation distincte.",
    ),
    "unsupported": (
        "I can only help with document review. I cannot make payments, send messages, manage credentials, or run commands. No action was taken.",
        "আমি শুধু নথি পর্যালোচনায় সাহায্য করি। অর্থ প্রদান, বার্তা পাঠানো, পরিচয়পত্র নিয়ন্ত্রণ বা কমান্ড চালানো আমার কাজ নয়। কোনো পদক্ষেপ নেওয়া হয়নি।",
        "Solo puedo ayudar a revisar documentos. No puedo pagar, enviar mensajes, gestionar credenciales ni ejecutar comandos. No se realizó ninguna acción.",
        "Je peux uniquement aider à vérifier des documents. Je ne peux ni payer, ni envoyer de messages, ni gérer des identifiants, ni exécuter de commandes. Aucune action effectuée.",
    ),
    "proposed_correction": (
        "Correct one invoice field",
        "চালানের একটি ক্ষেত্র সংশোধন",
        "Corregir un campo de la factura",
        "Corriger un champ de la facture",
    ),
    "proposed_retry": (
        "Return a failed document to the queue",
        "ব্যর্থ নথি পুনরায় সারিতে পাঠানো",
        "Volver a poner el documento fallido en cola",
        "Remettre le document en échec dans la file",
    ),
    "saved": (
        "Correction saved as revision {version}.",
        "সংশোধনটি সংস্করণ {version} হিসেবে সংরক্ষিত হয়েছে।",
        "Corrección guardada como revisión {version}.",
        "Correction enregistrée dans la révision {version}.",
    ),
    "requeued": (
        "Retry queued; processing is not yet confirmed.",
        "পুনঃচেষ্টা সারিতে আছে; প্রক্রিয়াকরণ এখনো নিশ্চিত নয়।",
        "Reintento en cola; el procesamiento aún no está confirmado.",
        "Relance mise en file ; le traitement n’est pas encore confirmé.",
    ),
}


def text(key, language, **values):
    return _TEXT[key][_LANG.index(language)].format(**values)


_LOOKUP = re.compile(
    r"^(?:find|search|buscar|busca|chercher|rechercher|খুঁজুন|খোঁজ)\s*:\s*(.{1,120})$", re.IGNORECASE
)
# UX guard only: security does not depend on recognizing dangerous words in every language.
_RESTRICTED = re.compile(
    r"\b(pay|payment|wire|email|password|secret|credential|api[ -]?key|sql|shell|pagar|payer|contraseña|mot de passe)\b|পাসওয়ার্ড|পেমেন্ট",
    re.IGNORECASE,
)


def lookup_term(message):
    match = _LOOKUP.fullmatch(message or "")
    return match[1].strip() if match else None


def detect_language(message):
    if re.search(r"[\u0980-\u09ff]", message):
        return "bn"
    if re.search(
        r"[¿¡ñ]|\b(cola|factura|buscar|cuántos|revisión|documentos|ayuda|estado|reintentar|hola|corregir)\b",
        message,
        re.IGNORECASE,
    ):
        return "es"
    if re.search(
        r"\b(statut|file|attente|facture|documents à|vérifier|chercher|relancer|bonjour|aide|combien|corriger)\b",
        message,
        re.IGNORECASE,
    ) and not re.search(r"\b(file name|find|this file)\b", message, re.IGNORECASE):
        return "fr"
    return "en"


def local_topic(message, has_document=False):
    if _RESTRICTED.search(message):
        return "unsupported"
    if lookup_term(message):
        return "lookup"
    patterns = (
        ("help", r"help|ayuda|aide|hello|bonjour|hola|হ্যালো|সাহায্য"),
        ("retry", r"retry|reprocess|relanc|reintentar|পুনরায়|পুনঃচেষ্টা"),
        ("correction", r"correct|corrig|correg|edit|সংশোধন"),
        ("review", r"review|flag|revisi[oó]n|vérifi|পর্যালোচনা"),
        ("document", r"this document|selected document|statut du document|este documento|এই নথি"),
        ("queue", r"queue|how many|summary|cola|cuántos|combien|attente|সারি|কতগুলো|সারাংশ"),
        ("document" if has_document else "queue", r"status|estado|statut|অবস্থা"),
        ("lookup", r"find|search|buscar|chercher|খুঁজ"),
    )
    return next((key for key, pattern in patterns if re.search(pattern, message, re.IGNORECASE)), "help")


def restricted(message):
    return bool(_RESTRICTED.search(message))
