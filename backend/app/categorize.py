"""Categorizacao por regras, sem IA paga.

Ordem: 1) regras aprendidas do usuario; 2) palavras-chave padrao (PT/PL/EN).
Quando o usuario corrige uma categoria na revisao da importacao, gravamos uma
regra aprendida com a palavra principal da descricao.
"""
import re
import unicodedata

DEFAULT_CATEGORIES = [
    ("Salário", "entrada"), ("Freelance", "entrada"), ("Outras entradas", "entrada"),
    ("Moradia", "saida"), ("Mercado", "saida"), ("Alimentação fora", "saida"),
    ("Transporte", "saida"), ("Combustível", "saida"), ("Contas e serviços", "saida"),
    ("Saúde", "saida"), ("Lazer", "saida"), ("Compras", "saida"),
    ("Educação", "saida"), ("Assinaturas", "saida"), ("Impostos e taxas", "saida"),
    ("Outros", "saida"),
]

KEYWORDS = {
    "Salário": ["salario", "wynagrodzenie", "pensja", "salary", "payroll"],
    "Mercado": ["biedronka", "lidl", "zabka", "auchan", "carrefour", "kaufland",
                "aldi", "netto", "stokrotka", "mercado", "supermercado"],
    "Alimentação fora": ["mcdonald", "kfc", "burger", "pizza", "restauracja",
                         "restaurante", "glovo", "pyszne", "wolt", "uber eats", "kawiarnia"],
    "Moradia": ["czynsz", "aluguel", "rent", "najem", "hipoteca", "kredyt mieszkaniowy"],
    "Transporte": ["mpk", "ztm", "jakdojade", "uber", "bolt", "pkp", "bilety", "parking"],
    "Combustível": ["orlen", "bp ", "shell", "circle k", "lotos", "paliwo", "combustivel"],
    "Contas e serviços": ["prad", "energia", "gaz", "woda", "internet", "orange",
                          "play", "t-mobile", "plus", "telefon", "tauron", "pge"],
    "Saúde": ["apteka", "farmacia", "medicover", "luxmed", "lekarz", "dentysta", "saude"],
    "Lazer": ["kino", "cinema", "teatr", "koncert", "steam", "playstation", "xbox"],
    "Assinaturas": ["netflix", "spotify", "youtube", "hbo", "disney", "amazon prime",
                    "apple.com", "google", "microsoft", "adobe"],
    "Compras": ["allegro", "amazon", "zalando", "ikea", "media expert", "x-kom", "empik"],
    "Educação": ["udemy", "coursera", "szkola", "kurs", "livraria", "ksiegarnia"],
    "Impostos e taxas": ["urzad skarbowy", "zus", "podatek", "imposto", "oplata", "prowizja"],
}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def suggest_category_name(description: str, kind: str) -> str:
    desc = normalize(description)
    for name, words in KEYWORDS.items():
        if any(w in desc for w in words):
            return name
    return "Outras entradas" if kind == "entrada" else "Outros"


def learned_pattern(description: str) -> str:
    """Extrai a palavra principal da descricao para virar regra aprendida."""
    words = [w for w in re.findall(r"[a-z]{3,}", normalize(description))
             if w not in {"platnosc", "przelew", "karta", "zakup", "transakcja", "pagamento"}]
    return words[0] if words else normalize(description).strip()[:40]
