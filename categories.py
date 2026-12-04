"""Category IDs (= CSV file names in the categories folder), their Polish display names, and the old Polish
IDs that are still accepted in config.ini, the price history and the missing-models data."""

# complete PCs: a separate feed without its own CSV file, valued as the sum of recognised parts
PCS = "pcs"

# shown in Discord messages (the notifications are in Polish)
LABELS = {
    PCS: "komputery",
    "cpu": "procesor",
    "motherboard": "płyta główna",
    "ram": "RAM",
    "gpu": "karta graficzna",
    "drives": "dysk",
    "psu": "zasilacz",
    "case": "obudowa",
    "cooling": "chłodzenie",
}

# category and folder names used before the project was translated to English
LEGACY_CATEGORIES = {
    "komputery": PCS,
    "procesor": "cpu",
    "plytaglowna": "motherboard",
    "dyski": "drives",
    "zasilacze": "psu",
    "obudowa": "case",
    "chlodzenie": "cooling",
}
LEGACY_FOLDERS = {"kategorie": "categories", "kategorie_test": "categories_test"}


def canonical(category: str) -> str:
    """Current ID of a category, also when given its old Polish name ("procesor" -> "cpu")."""
    category = category.strip().lower()
    return LEGACY_CATEGORIES.get(category, category)


def canonical_folder(folder: str) -> str:
    return LEGACY_FOLDERS.get(folder.strip(), folder.strip())


def label(category: str) -> str:
    return LABELS.get(category, category)
