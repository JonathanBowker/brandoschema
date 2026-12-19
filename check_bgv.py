"""Check a brand's BGV files. Needs Python 3.10 and the free rdflib library (pip install rdflib).

  python check_bgv.py FILE_OR_FOLDER ... [--today 2026-12-19]

Give it every .json and .jsonld file for the brand at once, so that it can follow links between them.
It works offline. Keep these three BGV files in the same folder as this script: brandoVoc_v1.4.ttl, context-v1.4.jsonld and context-v1.4-prefixes.jsonld.

ERROR  something is wrong, missing or would be lost. Fix it
CHECK  a person should look at this
It can't tell whether the content is right, or whether the person named really approved it. It checks the wording of rules in English only.

It reads ordinary JSON-LD: a list of items, @graph, @list, @set, @reverse, typed values, languages, @base, your own short names and full web addresses.
It doesn't read @included, @nest, @index or @json, and it never loads a context from the web.
"""
import argparse, json, logging, re, sys
from datetime import date
from difflib import SequenceMatcher, get_close_matches
from itertools import combinations
from pathlib import Path

import rdflib
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS, SKOS, XSD

rdflib.NORMALIZE_LITERALS = False   # keep each value as it was written
logging.getLogger("rdflib").setLevel(logging.CRITICAL)   # this script says what is wrong in its own words
HERE, B, S = Path(__file__).resolve().parent, "https://brandoschema.com/", "https://schema.org/"
VOCABULARY, CONTEXT, PREFIXED = HERE / "brandoVoc_v1.4.ttl", HERE / "context-v1.4.jsonld", "context-v1.4-prefixes.jsonld"
NOWHERE = "https://relative.invalid/"   # where an address that isn't complete ends up
SCHEMA = set("""name description about audience Audience audienceType citation CreativeWork encoding encodingFormat isBasedOn itemReviewed jurisdiction keywords temporalCoverage
MediaObject mentions dateCreated contentUrl url sku Product Organization SoftwareApplication Person Brand Thing image logo slogan maintainer identifier hasPart isPartOf WebPage""".split())
KEYWORDS = {"@context", "@id", "@type", "@graph", "@value", "@language", "@list", "@set", "@reverse", "@direction"}
UNREAD = {"@included", "@nest", "@index", "@json"}
# Kinds of Schema.org thing, so that a link to a file counts as a link to a piece of work
PARENT = {S + "MediaObject": S + "CreativeWork", S + "Report": S + "CreativeWork", S + "Claim": S + "CreativeWork", S + "WebPage": S + "CreativeWork",
          S + "Collection": S + "CreativeWork", S + "Product": "https://ref.gs1.org/voc/Product", "https://ref.gs1.org/voc/Product": S + "Product"}
COUNTRIES = set("""AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ
DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN
KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW
PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW""".split())
# Used on these entities in earlier versions. Older files still work
ONCE = {("enforcementLevel", "Policy"), ("appliesTo", "Policy"), ("brandName", "VisualStyle")}
CHANNELS = ["website", "email", "social media", "paid advertising", "print", "packaging", "shop", "event", "customer support", "video", "audio", "presentation"]
SAME_CHANNEL = {"web": "website", "site": "website", "online": "website", "social": "social media", "ads": "paid advertising", "paid ads": "paid advertising", "e-mail": "email", "events": "event", "brochure": "print"}
LEVELS = ["mandatory", "advisory", "conditional"]
# Retired fields that held requirements, and fields about the law, consent, a licence or a required review
BINDING = ["mustDos", "mustNotDos", "guardRails", "visualUsageGuidelines", "audioUsageGuidelines", "temporaryOverrides"]
LEGAL = {"imageConsent": "consent|permission|release", "voiceConsent": "consent|permission|release", "voiceAiNotice": r"\bAI\b|synthetic|generated", "typefaceLicence": "licen[cs]e", "reviewWorkflow": "review|approv|check"}
ONE_VALUE = ["ruleType", "status", "startDate", "endDate", "approvalStatus", "decisionDate", "approvalExpires", "owner"]
# These must lead to something in the files, wherever its address is
NEEDED = {B + n for n in ("hasRule", "changesRule", "exceptionToRule", "breaksRule", "decisionAgainst", "drawsOn")}
SAYS_NO = r"^\s*no\b|\bbe no\b|\b(not|never|avoid|don['’]t|can['’]t|cannot|mustn['’]t|isn['’]t|aren['’]t|shouldn['’]t|out of)\b"
# An instruction can follow an opening phrase, such as "In the launch, don't use flash"
OPENING = r"^\s*(?:in|on|at|for|from|to|by|with|during|throughout|until|before|after|when|whenever|while|where|if|unless|outside|within|as)\b"
FORBIDS = (r"^\s*(don['’]t|do not|never|no|avoid)\b|\b(must not|mustn['’]t|may not|cannot|can['’]t|not allowed|isn['’]t allowed)\b"
           rf"|{OPENING}[^.!?]*[,:]\s*(don['’]t|do not|avoid)\b|{OPENING}[^.!?,:]*[,:]\s*(never|no)\b")
LABELS = {"required", "prohibited", "reviewed", "escalated", "discouraged", "approved", "rule"}
SMALL = set("a an the and or in on of to for with when it is be as by do not don't don’t never must may can no any every our your use".split())


class Report:
    def __init__(self): self.lines = []
    def error(self, where, text): self.add("ERROR", where, text)
    def check(self, where, text): self.add("CHECK", where, text)
    def add(self, kind, where, text):
        if (kind, where, text) not in self.lines: self.lines.append((kind, where, text))


class Vocabulary:
    def __init__(self, vocabulary=VOCABULARY, context=CONTEXT):
        self.g = g = Graph().parse(vocabulary)
        load = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))["@context"]
        self.context = load(context)
        self.files = {B + "context-v1.4.jsonld": self.context, B + PREFIXED: load(Path(context).with_name(PREFIXED) if Path(context).with_name(PREFIXED).exists() else HERE / PREFIXED)}
        self.known = {str(s) for s in g.subjects(RDF.type) if str(s).startswith(B)}
        self.classes = {str(s) for s in g.subjects(RDF.type, OWL.Class)}
        self.retired = {str(s): sorted(str(o) for o in g.objects(s, URIRef("http://purl.org/dc/terms/isReplacedBy"))) for s in g.subjects(OWL.deprecated)}
        self.address = {k: expand(k, self.context) for k in self.context}
        self.key = {a: k for k, a in self.address.items() if ":" not in k}
        self.own, self._takes = {}, {}

    def up(self, kinds):
        found, todo = set(), [str(k) for k in kinds]
        while todo:
            k = todo.pop()
            if k not in found:
                found.add(k)
                todo += [str(o) for p in (RDFS.subClassOf, OWL.equivalentClass) for o in self.g.objects(URIRef(k), p)] + ([PARENT[k]] if k in PARENT else []) + self.own.get(k, [])
        return found

    def used_on(self, p): return {str(o) for q in (RDFS.domain, URIRef(S + "domainIncludes")) for o in self.g.objects(URIRef(p), q)}

    def takes(self, p):
        """The entities it can link to, the kind of plain value it takes, and any fixed list."""
        if p not in self._takes:
            found = [o for q in (RDFS.range, URIRef(S + "rangeIncludes")) for o in self.g.objects(URIRef(p), q)]
            lists = [[str(v) for v in Collection(self.g, self.g.value(o, OWL.oneOf))] for o in found if self.g.value(o, OWL.oneOf)]
            plain = [o for o in found if str(o).startswith((str(XSD), str(RDF)))]
            self._takes[p] = {str(o) for o in found if isinstance(o, URIRef) and o not in plain}, plain[0] if plain else None, lists[0] if lists else None
        return self._takes[p]

    def name(self, a): return self.key.get(a, "bgv:" + a.removeprefix(B) if a.startswith(B) else a.replace(S, "schema:"))


def expand(name, terms, seen=()):
    """The full web address of a name, going by the contexts that apply. None if a context switches the name off."""
    if name in terms and name not in seen:
        v = terms[name]
        v = v.get("@id", name) if isinstance(v, dict) else v
        return v if v is None or v == name and ":" not in v else expand(v, terms, (*seen, name))
    head, colon, rest = name.partition(":")
    if colon and not rest.startswith("//") and head in terms and head not in seen:
        start = expand(head, terms, (*seen, head)) if isinstance(terms[head], str) and ":" in terms[head] and not terms[head].startswith("http") else terms[head].get("@id") if isinstance(terms[head], dict) else terms[head]
        return (start or "") + rest
    return name if colon or name.startswith("@") else terms.get("@vocab", "") + name if terms.get("@vocab") else name


def once(pairs):
    keys = [k for k, _ in pairs]
    twice = {k for k in keys if keys.count(k) > 1}
    if twice: raise ValueError(f"{', '.join(sorted(twice))} is there twice in one item, so one value would be lost")
    return dict(pairs)


def is_date(v):
    try: return len(v) == 10 and bool(date.fromisoformat(v))
    except (TypeError, ValueError): return False


def near(name, choices, cutoff=0.75):
    found = [c for c in get_close_matches(str(name), choices, 2, cutoff) if c != name]
    return f". Did you mean {found[0]}?" if found else ""


def role_of(by): return " ".join(by.partition(",")[2].split()).casefold()
def same(a): return " ".join(str(a).split()).casefold()


def read(where, raw, V, R):
    """One file: every name is defined, and nothing would be lost. Returns its data."""
    try: doc = json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw, object_pairs_hook=once)
    except RecursionError: return R.error(where, "has too many levels inside each other to read")
    except UnicodeDecodeError: return R.error(where, "isn't saved as UTF-8, which JSON needs")
    except ValueError as e: return R.error(where, f"can't be read: {e}")
    try: return data_in(where, doc, V, R)
    except RecursionError: return R.error(where, "has too many levels inside each other to read")


def data_in(where, doc, V, R):
    def mentions(n):
        return any(k in V.address or re.match(r"(bgv|brando|schema):|@(id|type|graph)$", k) or mentions(v) for k, v in n.items()) if isinstance(n, dict) else isinstance(n, list) and any(map(mentions, n))
    tops = doc if isinstance(doc, list) else [doc]
    if not all(isinstance(t, dict) for t in tops) or not tops: return R.error(where, "isn't a BGV file. It should hold an item, or a list of them")
    if not any("@context" in t for t in tops) and not mentions(doc): return R.check(where, "isn't a BGV file, so it was skipped")
    older = [False]

    def context(given, terms, item):
        """The names that apply after one more @context. None if this script can't go on."""
        terms = dict(terms)
        for c in given if isinstance(given, list) else [given]:
            if isinstance(c, str):
                if c not in V.files: return R.error(item, f"uses the context {c}. Use {B}context-v1.4.jsonld")
                terms |= V.files[c]
            elif isinstance(c, dict):
                for k, v in c.items():
                    if k in V.address and k in terms and (v is None or expand(k, {**terms, **c}) != V.address[k]): R.error(item, f"its own @context changes what {k} means")
                terms |= c
            else: return R.error(item, "has an empty @context, so software can't tell what the names mean")
        return terms

    def known(name, item, as_type, terms):
        a, what = expand(name, terms), "an entity" if as_type else "a property"
        if a is None: R.error(item, f"{name} is switched off by its own @context")
        elif not re.match(r"[\w.+-]+:", a): R.error(item, f"{name} isn't defined, so software would drop it{near(name, V.key.values())}")
        elif not a.startswith("http"): R.error(item, f"{name} has a short name that isn't defined, so software can't look it up")
        elif a.startswith(B):
            n = a[len(B):]
            if a not in V.known: R.error(item, f"BGV has no {name}{near(name.split(':')[-1], [k[len(B):] for k in V.known] if ':' in name else list(V.key.values()))}")
            elif (a in V.classes) != as_type: R.error(item, f"{name} isn't {what}")
            elif a in V.retired: R.check(item, f"{name} is an older name. It still works, but new files use {' and '.join(V.name(r) for r in V.retired[a])}")
        elif re.match(r"https?://schema\.org/", a) and a.split("schema.org/")[1] not in SCHEMA:
            n = a.split("schema.org/")[1]
            (R.error if near(n, SCHEMA) else R.check)(item, f"look up {name} on schema.org{near(n, SCHEMA)}")

    def walk(node, terms, inside, top=False):
        """Returns the same item with each context put in place of its address."""
        if isinstance(node, list): return [walk(n, terms, inside, top) for n in node]
        if not isinstance(node, dict): return node
        out, item = {}, str(node.get("@id") or node.get("schema:name") or inside)
        if "@context" in node:
            terms = context(node["@context"], terms, item)
            if terms is None: raise LookupError
            g = node["@context"]
            out["@context"] = [V.files[c] if isinstance(c, str) else c for c in (g if isinstance(g, list) else [g])]
            older[0] |= top and not any(c in V.files for c in (g if isinstance(g, list) else [g]) if isinstance(c, str))
        word = lambda k: terms[k] if isinstance(terms.get(k), str) and terms[k].startswith("@") else k
        have = {word(k): v for k, v in node.items()}
        if isinstance(have.get("@id"), str): item = have["@id"]
        if top and "@graph" not in have and "@value" not in have:
            missing = [k for k in ("@id", "@type") if k not in have]
            if missing: (R.check if older[0] and missing == ["@id"] else R.error)(item, f"has no {' or '.join(missing)}")
        for k, v in node.items():
            w = word(k)
            if w == "@context": continue
            if w.startswith("@"):
                if w in UNREAD: R.error(item, f"{k} isn't something this script can read")
                elif w not in KEYWORDS: R.error(item, f"{k} isn't a JSON-LD keyword{near(k, KEYWORDS)}")
                if w == "@type" and "@value" not in have:
                    for t in v if isinstance(v, list) else [v]:
                        if isinstance(t, str): known(t, item, True, terms)
                        else: R.error(item, "its @type should be a name")
                if w == "@id" and not isinstance(v, str): R.error(item, "its @id should be one web address")
                if w == "@graph" and not isinstance(v, (list, dict)): R.error(item, "@graph should hold a list of items")
                if w == "@reverse" and isinstance(v, dict):
                    for r in v: known(r, item, False, terms)
                    out[k] = {r: walk(x, terms, item) for r, x in v.items()}
                else: out[k] = walk(v, terms, item, w == "@graph") if w in ("@graph", "@list", "@set") else v
                continue
            known(k, item, False, terms)
            if v is None or v == [] or isinstance(v, dict) and (v.get("@value", 0) is None or v in ({}, {"@list": []}, {"@set": []})): R.error(item, f"{k} is empty")
            out[k] = walk(v, terms, item)
        return out

    g = Graph()
    for t in tops:
        if "@context" not in t: R.error(where, "has no @context, so software can't tell what the names mean"); continue
        try: g += Graph().parse(data=json.dumps(walk(t, {}, where, True)), format="json-ld", publicID=NOWHERE)
        except LookupError: continue
        except RecursionError: raise
        except Exception as e: R.error(where, f"can't be turned into data: {type(e).__name__}: {str(e)[:100]}")
    if not len(g): return R.error(where, "gives no data. Software would read it as empty")
    g.older = older[0]
    return flat(g)


def flat(g):
    """BGV doesn't use the order of a list, so each member counts as a value of its own."""
    for s, p, o in list(g):
        if p != RDF.rest and (isinstance(o, BNode) and (o, RDF.first, None) in g or o == RDF.nil):
            members = list(Collection(g, o)) if o != RDF.nil else []
            g.remove((s, p, o))
            for m in members: g.add((s, p, m))
    for s in set(g.subjects(RDF.first)): g.remove((s, None, None))
    return g


def gtin_ok(v): return bool(re.fullmatch(r"\d{8}|\d{12,14}", v)) and sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(reversed(v))) % 10 == 0


def value_problem(p, o, V, strict):
    """What is wrong with one value: (kind, text) or None."""
    links, plain, fixed = V.takes(p)
    n, v, text = V.name(p), str(o), isinstance(o, Literal)
    if text and not v.strip(): return "ERROR", f"{n} is empty"
    if not text:
        return ("ERROR", f"{n} takes plain text, not an item") if not links and plain != XSD.anyURI else None
    if links and not plain and not fixed: return "ERROR", f'{n} needs a link, such as {{"@id": "https://..."}}, not the text "{v[:40]}"'
    if fixed: return None if v in fixed else ("ERROR", f'{n} can\'t be "{v}". Use one of: {", ".join(fixed)}')
    if plain == XSD.date: return ("ERROR", f"{n} needs a date such as 2026-12-31") if not is_date(v) else None if o.datatype == XSD.date else ("CHECK", f"{n} is text here, not a date. Use the BGV context files")
    if plain == XSD.integer: return None if re.fullmatch(r"-?\d+", v) and o.datatype != XSD.boolean else ("ERROR", f"{n} needs a whole number")
    if plain == XSD.boolean: return None if o.datatype == XSD.boolean else ("ERROR", f"{n} needs true or false, without quotation marks")
    if plain == XSD.anyURI and not links: return None if re.match(r"https?://\S+$", v) else ("ERROR", f"{n} needs a web address")
    if plain == RDF.langString: return None if o.language else ("ERROR", f'{n} needs a language, such as {{"@value": "...", "@language": "en"}}')
    if o.datatype not in (None, XSD.string, RDF.langString, XSD.anyURI): return "ERROR", f"{n} needs text, in quotation marks"
    short = p[len(B):]
    if short == "region" and (not re.fullmatch(r"[A-Z]{2}(-[A-Z0-9]{1,3})?", v) or v[:2] not in COUNTRIES): return "ERROR", f'{n} "{v}" isn\'t an ISO 3166 code{". Use GB" if v == "UK" else ""}'
    if short == "colourHex" and not re.fullmatch(r"#([0-9A-Fa-f]{3,4}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})", v): return "ERROR", f'{n} "{v}" isn\'t a hex code, such as #1A2B3C'
    if short == "appliesToGTIN" and not gtin_ok(v): return "ERROR", f'{n} "{v}" isn\'t a valid GTIN. Check the number of digits, and the last one'
    if short == "channel" and v not in CHANNELS: return "CHECK", f'{n} "{v}" isn\'t on the usual list{". Use " + SAME_CHANNEL[v.lower()] if v.lower() in SAME_CHANNEL else near(v.lower(), CHANNELS)}'
    if short == "enforcementLevel" and v not in LEVELS: return "ERROR" if strict else "CHECK", f'{n} is "{v}". New files use mandatory, advisory or conditional{"" if strict else ". Say what this one means"}'
    if v.lstrip()[:1] in "{[" and p not in V.retired: return "CHECK", f"{n} holds JSON inside text. Software reads it as plain words"


def check(g, V, R, today):
    """The whole dataset: values and links, then rules, approvals and claims."""
    b = lambda n: URIRef(B + n)
    kinds = {s: V.up(g.objects(s, RDF.type)) for s in set(g.subjects())}
    of = lambda *names: sorted({s for s, k in kinds.items() if k & {B + n for n in names}})
    get = lambda s, n: sorted((str(o) for o in g.objects(s, b(n))), key=str.casefold)
    one = lambda s, n: (get(s, n) or [None])[0]
    label = lambda s: str(min(g.objects(s, URIRef(S + "name")), default="") or (s if isinstance(s, URIRef) else "an item with no @id"))
    home = {m[0] for s in kinds if isinstance(s, URIRef) and kinds[s] and (m := re.match(r"https?://[^/]+", str(s)))}
    here = [str(s) for s in kinds if isinstance(s, URIRef) and kinds[s]]

    for a in {x for t in g for x in t if isinstance(x, URIRef)}:
        if str(a).startswith(NOWHERE): R.error(str(a)[len(NOWHERE):] or "an item", "isn't a full web address")
        elif re.search(r"\s", str(a)): R.error(str(a), "has a space in its web address")
    for s, p, o in g:
        if str(p) in (S + "about", S + "itemReviewed") and isinstance(o, URIRef) and not kinds.get(o) and any(str(o).startswith(h + "/") for h in home): R.error(label(s), f"{V.name(str(p))} leads to {o}, which isn't in these files{near(o, here, .9)}")
        if not str(p).startswith(B) or str(p) not in V.known or str(p) in V.classes: continue
        n, places = V.name(str(p)), V.used_on(str(p))
        wrong = value_problem(str(p), o, V, B + "Rule" in kinds[s])
        if wrong: R.add(wrong[0], label(s), wrong[1])
        if not kinds[s]:
            R.error(label(s), f"has {n} but no @type, so nobody can tell what it is"); continue
        if places and not places & kinds[s]:
            if any((str(p)[len(B):], t.removeprefix(B)) in ONCE for t in kinds[s]): R.check(label(s), f"{n} used to go here. In new files, put it on each rule")
            else: R.error(label(s), f"{n} doesn't belong on {', '.join(V.name(str(t)) for t in g.objects(s, RDF.type))}")
        links = V.takes(str(p))[0]
        if isinstance(o, URIRef) and links:
            if not kinds.get(o):
                if any(str(o).startswith(h + "/") for h in home) or str(p) in NEEDED or near(o, here, .95): R.error(label(s), f"{n} leads to {o}, which isn't in these files{near(o, here, .9)}")
            elif S + "Thing" not in links and not links & kinds[o]: R.error(label(s), f"{n} leads to {', '.join(V.name(str(t)) for t in g.objects(o, RDF.type))}, not {' or '.join(sorted(V.name(x) for x in links))}")
    for s in kinds:
        own = {str(t) for t in g.objects(s, RDF.type) if str(t) in V.classes}
        for x, y in combinations(sorted(own), 2):
            if x not in V.up([y]) and y not in V.up([x]): R.error(label(s), f"is marked as both {V.name(x)} and {V.name(y)}. Two items may share one @id: {s}")
        for n in ONE_VALUE + (["enforcementLevel"] if B + "Rule" in kinds[s] else []):
            if len(get(s, n)) > 1: R.error(label(s), f"has more than one {V.name(B + n)}: {', '.join(get(s, n))}")
        for p, n in ((URIRef(S + "name"), "schema:name"), *(((b("statement"), "shared.statement"),) if kinds[s] & {B + x for x in ("Rule", "ProductClaim", "SustainabilityStatement", "RegulatoryDisclosure")} else ())):
            langs = [o.language for o in g.objects(s, p) if isinstance(o, Literal)]
            if len(langs) > len(set(langs)): R.error(label(s), f"has more than one {n} in the same language")

    holder, brand_of = {}, lambda s: set(g.objects(s, b("belongsToBrand")))
    for h, r in g.subject_objects(b("hasRule")): holder.setdefault(r, []).append(h)
    homes = lambda r: [h for h in holder.get(r, []) if kinds[h] & {B + "Policy", B + "Standard"}]
    roles = lambda s, n="approver": {same(x): x for x in get(s, n)}
    brand_roles = lambda r: {k: v for x in brand_of(r) or of("Brand") for k, v in roles(x).items()}

    latest = {}   # what was decided last about each thing
    for d in of("ApprovalDecision"):
        for w in g.objects(d, b("checkedWork")):
            if w not in latest or (one(d, "decisionDate") or "9999") >= (one(latest[w], "decisionDate") or "9999"): latest[w] = d
        state, by, when = one(d, "approvalStatus"), get(d, "decidedBy"), one(d, "decisionDate")
        if not state: R.error(label(d), "has no decision status")
        if not get(d, "checkedWork"): R.error(label(d), "doesn't say what was decided on")
        if state and state != "waiting":
            if not by: R.error(label(d), "doesn't say who decided")
            for x in by:
                if not role_of(x): R.error(label(d), f'"{x}" should be a name, a comma and a role, such as "Priya Shah, Head of Brand"')
            if not when: R.error(label(d), "doesn't say when it was decided")
            elif is_date(when) and when > today: R.error(label(d), f"is dated {when}, which hasn't happened yet")
            for k, role in roles(d).items():
                if by and k not in map(role_of, by): R.error(label(d), f"needed {role}, but {' and '.join(by)} decided")
        elif state == "waiting" and by: R.error(label(d), "is waiting, but says who decided")
        if state == "approved with conditions" and not get(d, "approvalCondition"): R.error(label(d), "doesn't give its condition")
        if one(d, "approvalExpires") and when and one(d, "approvalExpires") < when: R.error(label(d), "ends before it was decided")

    def can_set_aside(d, rule):
        """The rule's own approver can. So can whoever settles a clash, if the decision lists both of the rules that clash."""
        by, need = set(map(role_of, get(d, "decidedBy"))), set(roles(rule))
        if need and need <= by: return True
        for other in set(g.objects(d, b("decisionAgainst"))) - {rule}:
            if (d, b("decisionAgainst"), rule) not in g: continue
            both = set(homes(rule)) & set(homes(other))
            if by & {k for h in both for k in roles(h)} or not both and by & set(brand_roles(rule)): return True
        return False

    def approved_by(s, what):
        """There is an approved decision about this, made by everyone whose approval it needs."""
        d = latest.get(s)
        if not d: return R.error(label(s), f"is marked approved, but no decision says who approved {what}")
        if one(d, "approvalStatus") not in ("approved", "approved with conditions"): return R.error(label(s), f"is marked approved, but the latest decision is {one(d, 'approvalStatus')}")
        if one(d, "approvalExpires") and one(d, "approvalExpires") < today: R.error(label(s), f"is marked approved, but its approval ended on {one(d, 'approvalExpires')}")
        by = " and ".join(get(d, "decidedBy"))
        for k, role in roles(s).items():
            if k not in map(role_of, get(d, "decidedBy")): R.error(label(s), f"needs approval from {role}, but {by} decided")
        start, when = one(s, "startDate"), one(d, "decisionDate")
        if start and when and start < when: R.error(label(s), f"starts on {start}, before it was approved on {when}")
        for x in g.objects(s, b("changesRule")):
            if not can_set_aside(d, x): R.error(label(s), f'changes "{label(x)}", which needs {" and ".join(get(x, "approver")) or "an approver"}. {by} can change it only by settling a clash, and the decision must then list both rules in approvals.decision_against')

    def dates(s):
        start, end = one(s, "startDate"), one(s, "endDate")
        if start and end and end < start: R.error(label(s), "ends before it starts")
        return start, end

    rules, live = of("Rule"), []
    for r in rules:
        name, kind, level, state = label(r), one(r, "ruleType"), one(r, "enforcementLevel"), one(r, "status")
        words = [str(o) for o in g.objects(r, b("statement")) if isinstance(o, Literal) and (o.language or "en").lower().startswith("en")]
        missing = [V.name(B + n) for n in ("statement", "ruleType", "status", "approver", "belongsToBrand") if not get(r, n)]
        if missing: R.error(name, f"is missing {', '.join(missing)}")
        if not g.value(r, URIRef(S + "name")): R.error(name, "is missing schema:name")
        if name.strip().casefold() in LABELS: R.error(name, "needs a name that says what the rule is about")
        if not get(r, "reason"): R.check(name, "doesn't say why it is there")
        if kind in ("must", "must not") and level not in ("mandatory", "advisory"): R.error(name, f'"{kind}" needs governance.enforcement_level of mandatory or advisory, not {level}')
        if kind == "may" and level not in (None, "conditional"): R.error(name, f'"may" can only be conditional, or have no strictness. It can\'t be {level}')
        if level == "conditional" and not get(r, "useApprover"): R.check(name, "is conditional, but approvals.use_approver doesn't say who approves each piece of work. Until it does, the rule's approver does")
        if level != "conditional" and get(r, "useApprover"): R.check(name, "isn't conditional, so approvals.use_approver does nothing")
        for w in words:
            if kind == "must not" and not re.search(SAYS_NO, w, re.I): R.check(name, f'says "must not", but its wording may read as something to do: "{w}"')
            if kind == "must" and re.search(FORBIDS, w, re.I): R.check(name, f'says "must", but its wording may say not to: "{w}"')
            if kind == "may" and not re.search(r"\b(may|can|allowed|free to|permitted)\b", w, re.I): R.check(name, f'says "may", but its wording may not: "{w}"')
            if kind == "may" and re.search(FORBIDS, w, re.I): R.check(name, f'says "may", but its wording may forbid something: "{w}"')
            if kind != "may" and re.search(r"\bonly\b", w, re.I): R.check(name, f'"only" can hide a second rule. Say what not to do, and use "unless": "{w}"')
            if len(w.split()) < 4: R.check(name, f'"{w}" may be too short to apply on its own')
        start, end = dates(r)
        scope = [n for n in ("region", "channel", "appliesTo", "appliesToProduct", "audienceSegment") if get(r, n)]
        changed = list(g.objects(r, b("changesRule")))
        if (kind == "may" and level != "conditional" or changed) and not scope: R.error(name, "gives permission or changes another rule, so it must say where it applies")
        for x in changed:
            if x == r or r in g.transitive_objects(x, b("changesRule")): R.error(name, "changes itself")
            elif one(x, "status") in ("draft", "withdrawn"): R.error(name, f'changes "{label(x)}", which is {one(x, "status")}')
            elif one(x, "endDate") and start and one(x, "endDate") < start: R.check(name, f'changes "{label(x)}", which ended first')
        for h in holder.get(r, []):
            if brand_of(h) and brand_of(r) and not brand_of(h) & brand_of(r): R.error(name, f"belongs to a different brand from {label(h)}")
            if B + "Campaign" in kinds[h]:
                if not any(label(h).casefold() in t.casefold() for t in get(r, "appliesTo")): R.error(name, f"belongs to a campaign, so applications.applies_to must name it: {label(h)}")
                first, last = one(h, "startDate"), one(h, "endDate")
                if first and (not start or start < first) or last and (not end or end > last): R.error(name, f"runs outside its campaign, {label(h)}")
        if r not in holder: R.check(name, "isn't in a policy, a standard or a campaign")
        named = {k for x in [r, *changed] for h in homes(x) for k in roles(h)} | set(brand_roles(r))
        for k, role in roles(r).items():
            if k not in named:
                where = " and ".join(label(h) for h in [*homes(r), *brand_of(r)]) or "its brand"
                (R.error if state == "approved" and (homes(r) or any(kinds.get(x) for x in brand_of(r))) else R.check)(name, f"says that {role} approves it, but approvals.approver on {where} doesn't name them")
        if state == "approved":
            if not start: R.error(name, "is approved, but has no start date")
            approved_by(r, "it")
            if end and end < today: R.check(name, f"ended on {end}")
            else:
                live.append(r)
                if start and start > today: R.check(name, f"doesn't start until {start}")
        elif state == "draft" and latest.get(r) and one(latest[r], "approvalStatus") == "approved": R.check(name, "is a draft, but a decision approves it")

    def overlap(a, c):
        """Some piece of work could fall under both."""
        late, soon = max(one(a, "startDate") or "", one(c, "startDate") or ""), min(one(a, "endDate") or "9999", one(c, "endDate") or "9999")
        return late <= soon and all(not (x := set(get(a, n))) or not (y := set(get(c, n))) or x & y for n in ("region", "channel", "appliesToProduct"))

    content = lambda r: {w for t in g.objects(r, b("statement")) for w in re.findall(r"[^\W\d_][\w'’]*", str(t).lower())} - SMALL
    for a, c in combinations(live, 2):
        types, levels = {one(a, "ruleType"), one(c, "ruleType")}, {one(a, "enforcementLevel"), one(c, "enforcementLevel")}
        if "advisory" in levels or not overlap(a, c) or c in g.transitive_objects(a, b("changesRule")) or a in g.transitive_objects(c, b("changesRule")): continue
        about, x, y = set(g.objects(a, b("governs"))) & set(g.objects(c, b("governs"))), content(a), content(c)
        opposite = "must not" in types and len(types) == 2
        if opposite and x & y and len(x & y) >= (.5 if about else .6) * min(len(x), len(y)) and (about or len(x & y) > 1): R.check(label(a), f'and "{label(c)}" seem to say opposite things. Can people follow both?')
        elif about and (opposite and "conditional" not in levels or set(roles(a)) != set(roles(c)) and levels == {"mandatory"}): R.check(label(a), f'and "{label(c)}" are about the same thing and may clash. Can people follow both?')
    for h in of("Policy", "Standard", "Brand"):
        held = h in {y for x in holder.values() for y in x}
        if held and not get(h, "approver"): R.error(label(h), "has rules but no approvals.approver, so nobody can approve them or settle a clash")
        if held and not get(h, "owner"): R.check(label(h), "has rules but no shared.owner, so nobody looks after it")
        if len(get(h, "approver")) > 1: R.check(label(h), "names more than one approver, so nobody can settle a clash alone")

    # Requirements that sit outside a rule
    binding = [(str(t), r) for r in live for t in g.objects(r, b("statement"))]
    for n in BINDING:
        for s, o in sorted(g.subject_objects(b(n))):
            like = next((r for t, r in binding if SequenceMatcher(None, same(t), same(o)).ratio() > .75), None)
            level = one(s, "enforcementLevel") or "mandatory"
            R.check(label(s), f'"{str(o)[:60]}" is in {V.name(B + n)}, an older field. ' + (f'The rule "{label(like)}" replaces it, so take it out' if like else f"It is still {level}, until an approved rule says the same. Write one"))
    governed = {o for r in live for o in g.objects(r, b("governs"))}
    def covered(s, words):
        """A live rule governs this entry and is about the subject. Going by the words works in English only."""
        return any((r, b("governs"), s) in g and any((t.language or "en")[:2] != "en" or re.search(words, t, re.I) for t in g.objects(r, b("statement"))) for r in live)
    for n, words in LEGAL.items():
        for s in sorted(set(g.subjects(b(n)))):
            if not covered(s, words): R.check(label(s), f"{V.name(B + n)} has no rule behind it. Write one that governs this entry. Until then, work it affects needs approval")

    for x in of("RuleException"):
        targets = list(g.objects(x, b("exceptionToRule")))
        if not targets: R.error(label(x), "doesn't say which rule it sets aside")
        if not one(x, "approvalExpires"): R.error(label(x), "has no end date")
        elif one(x, "approvalExpires") < today: R.check(label(x), f"ended on {one(x, 'approvalExpires')}")
        for w in g.objects(x, b("checkedWork")):
            if kinds.get(w, set()) & {B + "Campaign", B + "Rule", B + "Policy"}: R.error(label(x), "is for one piece of work only. For more than that, write a rule with governance.changes_rule")
        for t in targets:
            if one(x, "approvalStatus") in ("approved", "approved with conditions") and get(x, "decidedBy") and not can_set_aside(x, t):
                R.error(label(x), f'sets aside "{label(t)}", which needs {" and ".join(get(t, "approver")) or "an approver"}, but {" and ".join(get(x, "decidedBy"))} decided')

    def only_mentioned(s):
        """Another file names it, but its own file wasn't given."""
        if any(str(p).startswith(B) and str(p) != B + "belongsToBrand" for p in g.predicates(s)): return False
        R.check(label(s), "is only mentioned here. Check its own file too")
        return True

    for c in of("ProductClaim", "SustainabilityStatement", "RegulatoryDisclosure"):
        if only_mentioned(c): continue
        claim = B + "RegulatoryDisclosure" not in kinds[c]
        missing = [V.name(B + n) for n in ("statement", "status", "approver", *(("hasEvidenceRecord",) if claim else ())) if not get(c, n)]
        if missing: R.error(label(c), f"is missing {', '.join(missing)}")
        if one(c, "status") == "approved": approved_by(c, "it")
        end = dates(c)[1]
        if end and end < today: R.check(label(c), f"ended on {end}")
        if not claim and c not in governed: R.check(label(c), "has no rule behind it. Write one that says where to show it. Until then, work it affects needs approval")
        for e in g.objects(c, b("hasEvidenceRecord")):
            if one(e, "endDate") and one(e, "endDate") < (end or today): R.error(label(c), f'relies on evidence that ended on {one(e, "endDate")}: {label(e)}')
            if one(e, "startDate") and one(c, "startDate") and one(e, "startDate") > one(c, "startDate"): R.error(label(c), f'starts before its evidence, {label(e)}')
    for e in of("ProhibitedExample", "DiscouragedExample"):
        if only_mentioned(e): continue
        bad = B + "ProhibitedExample" in kinds[e]
        if not get(e, "statement"): (R.error if bad else R.check)(label(e), "doesn't give the wording to recognise, in shared.statement")
        if not get(e, "breaksRule"): R.error(label(e), "doesn't link to the rule it breaks, with governance.breaks_rule")
        for r in g.objects(e, b("breaksRule")):
            if one(r, "enforcementLevel") and (one(r, "enforcementLevel") == "advisory") == bad: R.check(label(e), f'is {"prohibited" if bad else "discouraged"}, but "{label(r)}" is {one(r, "enforcementLevel")}')
    for x, y in combinations(of("Brand"), 2):
        if same(label(x)) == same(label(y)): R.check(label(x), f"has two web addresses: {x} and {y}. Are they the same brand?")
    for s in of(*[k[len(B):] for k in V.classes]):
        if s not in rules: dates(s)

    # A brand's own dictionary
    status = URIRef("http://www.w3.org/2003/06/sw-vocab-status/ns#term_status")
    for e in sorted({s for k in (RDFS.Class, OWL.Class, RDF.Property) for s in g.subjects(RDF.type, k)}):
        is_class = bool({RDFS.Class, OWL.Class} & set(g.objects(e, RDF.type)))
        if is_class and (e, RDF.type, RDF.Property) in g: R.error(str(e), "is marked as both an entity and a property")
        parts = {"a name": RDFS.label, "a definition": RDFS.comment, "an example": SKOS.example, "an owner": URIRef(S + "maintainer"), "a status": status}
        missing = [n for n, p in parts.items() if not g.value(e, p)] + ([] if is_class or g.value(e, RDFS.range) else ["an expected value"])
        if missing: R.error(str(e), f"is missing {', '.join(missing)}")
        if str(e).startswith(B): R.error(str(e), "uses BGV's address. Use your own")
        nearest = [(p, str(o)) for p in (RDFS.subClassOf, RDFS.subPropertyOf, SKOS.broader) for o in g.objects(e, p) if str(o).startswith(B)]
        if not nearest: R.error(str(e), "doesn't link to the nearest BGV entry")
        for p, o in nearest:
            if o not in V.known: R.error(str(e), f"links to {o}, which BGV doesn't have")
            elif p != SKOS.broader and ((o in V.classes) != (p == RDFS.subClassOf) or is_class != (p == RDFS.subClassOf)): R.error(str(e), f"uses the wrong kind of link to {V.name(o)}")
        states = {str(o) for o in g.objects(e, status)}
        if states - {"draft", "approved", "rejected"}: R.error(str(e), f"has the status {', '.join(sorted(states))}. Use draft, approved or rejected")
        elif len(states) > 1: R.error(str(e), "has more than one status")
        elif states and states != {"approved"}: R.check(str(e), f"is {min(states)}, so don't use it yet")


def run_text(text, today=None, folder=None, V=None, where="the file"): return run([(where, text)], today, V=V or Vocabulary(Path(folder) / VOCABULARY.name, Path(folder) / CONTEXT.name))


def run(paths, today=None, vocabulary=VOCABULARY, context=CONTEXT, V=None):
    V, R, g, size = V or Vocabulary(vocabulary, context), Report(), Graph(), 0
    files = [p for p in paths if isinstance(p, tuple)]
    for p in (Path(p) for p in paths if not isinstance(p, tuple)):
        found = sorted(f for f in p.rglob("*") if f.suffix in (".json", ".jsonld") and f.is_file()) if p.is_dir() else [p]
        if not found: R.error(str(p), "has no .json or .jsonld files in it")
        for f in found:
            try: files.append((f.relative_to(p).as_posix() if p.is_dir() else f.name, f.read_bytes()))
            except OSError as e: R.error(str(f), f"can't be opened: {e.strerror}")
    for where, raw in files:
        data = read(where, raw, V, R)
        if data is not None: g += data; size += len(data)
    V.own = {}
    for a in {str(o) for o in g.objects(None, RDF.type)} - V.classes:   # a brand's own entities count as the BGV ones they extend
        V.own[a] = [str(o) for o in g.objects(URIRef(a), RDFS.subClassOf)]
    if len(g): check(g, V, R, today or date.today().isoformat())
    elif not any(k == "ERROR" for k, _, _ in R.lines): R.error("files", "none of them is a BGV file")
    return R.lines, len(files), size


if __name__ == "__main__":
    a = argparse.ArgumentParser(description="Check a brand's BGV files.")
    a.add_argument("paths", nargs="+"); a.add_argument("--today")
    a = a.parse_args()
    if a.today and not is_date(a.today): sys.exit("--today needs a date such as 2026-12-31")
    lines, files, size = run(a.paths, a.today)
    for kind, where, text in sorted(lines, key=lambda x: (x[0] != "ERROR", x[1])): print(f"{kind}  {where}: {text}")
    errors = sum(k == "ERROR" for k, _, _ in lines)
    print(f"\n{files} file{'s' * (files != 1)}, {size} statements, {errors} error{'s' * (errors != 1)}, {len(lines) - errors} to check")
    sys.exit(1 if errors else 0)
