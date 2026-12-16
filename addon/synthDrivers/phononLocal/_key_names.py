# SPDX-License-Identifier: GPL-2.0-or-later
"""Language-specific prompts for explicit spelling and keyboard feedback."""
import unicodedata

# The optional-language Latin names and digits follow the Phonon v0.8.5
# normalizer (Gradium, MIT/Apache-2.0), adapted for short speech requests.
_LATIN = {
    "en": "A bee see dee ee eff jee aitch eye jay kay ell em en oh pee cue ar ess tee you vee double_you ex why zed",
    "fr": "a b\u00e9 c\u00e9 d\u00e9 euh effe g\u00e9 ache i ji ka elle emme enne o p\u00e9 ku erre esse t\u00e9 u v\u00e9 double_v\u00e9 iks i_grec z\u00e8de",
    "de": "ah beh zeh deh eh eff geh hah ih jott kah ell emm enn oh peh kuh err ess tee u fau weh iks ypsilon zett",
    "es": "a be ce de e efe ge hache i jota ka ele eme ene o pe cu erre ese te u uve uve_doble equis ye zeta",
    "pt": "\u00e1 b\u00ea c\u00ea d\u00ea \u00e9 efe g\u00ea ag\u00e1 i jota c\u00e1 ele eme ene \u00f3 p\u00ea qu\u00ea erre esse t\u00ea u v\u00ea d\u00e1blio xis \u00edpsilon z\u00ea",
    "fi": "aa bee see dee ee \u00e4f gee hoo ii jii koo \u00e4l \u00e4m \u00e4n oo pee kuu \u00e4r \u00e4s tee uu vee kaksoisvee \u00e4ks yy tset",
    "sv": "a be se de e eff ge h\u00e5 i ji k\u00e5 ell emm enn o pe ku \u00e4rr ess te u ve dubbel_ve eks y s\u00e4ta",
    "no": "a be se de e eff ge h\u00e5 i j\u00e5dd k\u00e5 ell emm enn o pe ku \u00e6rr ess te u ve dobbelt_ve eks y sett",
    "it": "a bi ci di e effe gi acca i i_lunga cappa elle emme enne o pi cu erre esse ti u vu doppia_vu ics ipsilon zeta",
    "nl": "aa bee cee dee ee ef gee haa ie jee kaa el em en oo pee kuu er es tee uu vee wee iks griekse_ij zet",
    "ar": "\u0625\u064a\u0647 \u0628\u064a \u0633\u064a \u062f\u064a \u0625\u064a \u0625\u0641 \u062c\u064a \u0625\u062a\u0634 \u0622\u064a \u062c\u064a\u0647 \u0643\u064a\u0647 \u0625\u0644 \u0625\u0645 \u0625\u0646 \u0623\u0648 \u0628\u064a \u0643\u064a\u0648 \u0622\u0631 \u0625\u0633 \u062a\u064a \u064a\u0648 \u0641\u064a \u062f\u0628\u0644\u064a\u0648 \u0625\u0643\u0633 \u0648\u0627\u064a \u0632\u062f",
    "hi": "\u090f \u092c\u0940 \u0938\u0940 \u0921\u0940 \u0908 \u090f\u092b\u093c \u091c\u0940 \u090f\u091a \u0906\u0908 \u091c\u0947 \u0915\u0947 \u090f\u0932 \u090f\u092e \u090f\u0928 \u0913 \u092a\u0940 \u0915\u094d\u092f\u0942 \u0906\u0930 \u090f\u0938 \u091f\u0940 \u092f\u0942 \u0935\u0940 \u0921\u092c\u094d\u0932\u094d\u092f\u0942 \u090f\u0915\u094d\u0938 \u0935\u093e\u0908 \u091c\u093c\u0947\u0921",
    "ko": "\uc5d0\uc774 \ube44 \uc528 \ub514 \uc774 \uc5d0\ud504 \uc9c0 \uc5d0\uc774\uce58 \uc544\uc774 \uc81c\uc774 \ucf00\uc774 \uc5d8 \uc5e0 \uc5d4 \uc624 \ud53c \ud050 \uc54c \uc5d0\uc2a4 \ud2f0 \uc720 \ube0c\uc774 \ub354\ube14\uc720 \uc5d1\uc2a4 \uc640\uc774 \uc81c\ud2b8",
    "ja": "\u30a8\u30fc \u30d3\u30fc \u30b7\u30fc \u30c7\u30a3\u30fc \u30a4\u30fc \u30a8\u30d5 \u30b8\u30fc \u30a8\u30a4\u30c1 \u30a2\u30a4 \u30b8\u30a7\u30fc \u30b1\u30fc \u30a8\u30eb \u30a8\u30e0 \u30a8\u30cc \u30aa\u30fc \u30d4\u30fc \u30ad\u30e5\u30fc \u30a2\u30fc\u30eb \u30a8\u30b9 \u30c6\u30a3\u30fc \u30e6\u30fc \u30d6\u30a4 \u30c0\u30d6\u30ea\u30e5\u30fc \u30a8\u30c3\u30af\u30b9 \u30ef\u30a4 \u30bc\u30c3\u30c8",
}

_DIGITS = {
    "en": "zero one two three four five six seven eight nine",
    "fr": "z\u00e9ro un deux trois quatre cinq six sept huit neuf",
    "de": "null eins zwei drei vier f\u00fcnf sechs sieben acht neun",
    "es": "cero uno dos tres cuatro cinco seis siete ocho nueve",
    "pt": "zero um dois tr\u00eas quatro cinco seis sete oito nove",
    "ar": "\u0635\u0641\u0631 \u0648\u0627\u062d\u062f \u0627\u062b\u0646\u0627\u0646 \u062b\u0644\u0627\u062b\u0629 \u0623\u0631\u0628\u0639\u0629 \u062e\u0645\u0633\u0629 \u0633\u062a\u0629 \u0633\u0628\u0639\u0629 \u062b\u0645\u0627\u0646\u064a\u0629 \u062a\u0633\u0639\u0629",
    "hi": "\u0936\u0942\u0928\u094d\u092f \u090f\u0915 \u0926\u094b \u0924\u0940\u0928 \u091a\u093e\u0930 \u092a\u093e\u0901\u091a \u091b\u0939 \u0938\u093e\u0924 \u0906\u0920 \u0928\u094c",
    "ja": "\u30bc\u30ed \u3044\u3061 \u306b \u3055\u3093 \u3088\u3093 \u3054 \u308d\u304f \u306a\u306a \u306f\u3061 \u304d\u3085\u3046",
    "ko": "\uacf5 \uc77c \uc774 \uc0bc \uc0ac \uc624 \uc721 \uce60 \ud314 \uad6c",
    "fi": "nolla yksi kaksi kolme nelj\u00e4 viisi kuusi seitsem\u00e4n kahdeksan yhdeks\u00e4n",
    "sv": "noll ett tv\u00e5 tre fyra fem sex sju \u00e5tta nio",
    "it": "zero uno due tre quattro cinque sei sette otto nove",
    "nl": "nul een twee drie vier vijf zes zeven acht negen",
}
_LATIN = {locale: tuple(names.replace("_", " ") for names in row.split()) for locale, row in _LATIN.items()}
_DIGITS = {locale: tuple(row.split()) for locale, row in _DIGITS.items()}

_NATIVE = {
    "ar": dict(zip("\u0627\u0628\u062a\u062b\u062c\u062d\u062e\u062f\u0630\u0631\u0632\u0633\u0634\u0635\u0636\u0637\u0638\u0639\u063a\u0641\u0642\u0643\u0644\u0645\u0646\u0647\u0648\u064a",
                   "\u0623\u0644\u0641 \u0628\u0627\u0621 \u062a\u0627\u0621 \u062b\u0627\u0621 \u062c\u064a\u0645 \u062d\u0627\u0621 \u062e\u0627\u0621 \u062f\u0627\u0644 \u0630\u0627\u0644 \u0631\u0627\u0621 \u0632\u0627\u064a \u0633\u064a\u0646 \u0634\u064a\u0646 \u0635\u0627\u062f \u0636\u0627\u062f \u0637\u0627\u0621 \u0638\u0627\u0621 \u0639\u064a\u0646 \u063a\u064a\u0646 \u0641\u0627\u0621 \u0642\u0627\u0641 \u0643\u0627\u0641 \u0644\u0627\u0645 \u0645\u064a\u0645 \u0646\u0648\u0646 \u0647\u0627\u0621 \u0648\u0627\u0648 \u064a\u0627\u0621".split(), strict=True)),
    "ko": dict(zip("\u1100\u1101\u1102\u1103\u1104\u1105\u1106\u1107\u1108\u1109\u110a\u110b\u110c\u110d\u110e\u110f\u1110\u1111\u1112",
                   "\uae30\uc5ed \uc30d\uae30\uc5ed \ub2c8\uc740 \ub514\uadff \uc30d\ub514\uadff \ub9ac\uc744 \ubbf8\uc74c \ube44\uc74d \uc30d\ube44\uc74d \uc2dc\uc637 \uc30d\uc2dc\uc637 \uc774\uc751 \uc9c0\uc752 \uc30d\uc9c0\uc752 \uce58\uc753 \ud0a4\uc754 \ud2f0\uc755 \ud53c\uc756 \ud788\uc757".split(), strict=True)),
    "de": {"\u00e4": "a Umlaut", "\u00f6": "o Umlaut", "\u00fc": "u Umlaut", "\u00df": "Eszett"},
    "es": {"\u00f1": "e\u00f1e"},
    "fi": {"\u00e5": "ruotsalainen oo", "\u00e4": "\u00e4\u00e4", "\u00f6": "\u00f6\u00f6"},
    "sv": {"\u00e5": "\u00e5", "\u00e4": "\u00e4", "\u00f6": "\u00f6"},
    "no": {"\u00e6": "\u00e6", "\u00f8": "\u00f8", "\u00e5": "\u00e5"},
    "fr": {"\u00e9": "e accent aigu", "\u00e8": "e accent grave", "\u00ea": "e accent circonflexe", "\u00e7": "c c\u00e9dille"},
    "pt": {"\u00e7": "c\u00ea cedilha", "\u00e3": "a til", "\u00f5": "o til"},
}


def key_name(key, locale, voice_locale):
    """Return a name for one key, never a rewrite of an ordinary text token."""
    if len(key) != 1:
        return None
    digit = unicodedata.decimal(key, None)
    if digit is not None and locale in _DIGITS:
        return _DIGITS[locale][digit]
    key = unicodedata.normalize("NFKC", key).lower()
    if len(key) != 1:
        return None
    if "a" <= key <= "z" and locale in _LATIN:
        if key == "z" and locale == "en" and (voice_locale or "").replace("-", "_").lower() == "en_us":
            return "zee"
        return _LATIN[locale][ord(key) - ord("a")]
    return _NATIVE.get(locale, {}).get(key)
