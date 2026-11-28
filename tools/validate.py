"""catalog.json'ı v3 şemasına ve şemanın anlatamadığı kurallara göre denetler.

    python tools/validate.py catalog.json

Hata varsa çıkış kodu 1'dir; Pages iş akışı bu durumda yayınlamaz, böylece bozuk bir
katalog uygulamalara hiç ulaşmaz. Uyarılar (eksik çeviri, SHA-256'sı olmayan dosya…)
yayını durdurmaz.
"""
import json
import os
import re
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema" / "catalog.v3.schema.json"
TEXT_FIELDS = ("name", "subtitle", "description")


def schema_errors(catalog: dict) -> list[str]:
    validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    messages = []
    for error in sorted(validator.iter_errors(catalog), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(part) for part in error.absolute_path) or "(kök)"
        messages.append(f"{where}: {_explain(error)}")
    return messages


def _explain(error) -> str:
    """oneOf/anyOf hatalarında jsonschema'nın genel mesajı yerine en anlamlı alt hatayı gösterir."""
    if error.context:
        best = min(error.context, key=lambda e: len(list(e.absolute_path)) * -1)
        return best.message
    return error.message


def rule_errors_and_warnings(catalog: dict, root: Path) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    languages = catalog.get("languages") or []
    default_lang = languages[0] if languages else None
    seen = set()
    for index, app in enumerate(catalog.get("apps") or []):
        if not isinstance(app, dict):
            continue
        app_id = app.get("id") or f"apps/{index}"
        if app_id in seen:
            errors.append(f"{app_id}: bu kimlik katalogda birden fazla kez geçiyor.")
        seen.add(app_id)

        for path in _media_paths(app):
            if not path.startswith("http") and not (root / path).is_file():
                errors.append(f"{app_id}: görsel repoda yok: {path}")

        if app.get("hidden"):
            continue   # ör. CLD Hub'ın kendi kaydı; mağazada görünmez
        for field in TEXT_FIELDS:
            value = app.get(field)
            if isinstance(value, dict):
                missing = [lang for lang in languages if not value.get(lang)]
                if default_lang in missing:
                    warnings.append(f"{app_id}: {field} varsayılan dilde ({default_lang}) yok.")
                elif missing:
                    warnings.append(f"{app_id}: {field} çevirisi eksik: {', '.join(missing)}")
        platforms = (app.get("release") or {}).get("platforms") or {}
        for platform, entry in platforms.items():
            if isinstance(entry, dict) and entry.get("url") and not entry.get("sha256") \
                    and app.get("status") == "released":
                warnings.append(f"{app_id}: {platform} dosyasının SHA-256'sı yok (indirme doğrulanamaz).")

    collection_ids = set()
    for index, collection in enumerate(catalog.get("collections") or []):
        if not isinstance(collection, dict):
            continue
        cid = collection.get("id") or f"collections/{index}"
        if cid in collection_ids:
            errors.append(f"Koleksiyon {cid}: bu kimlik birden fazla kez geçiyor.")
        collection_ids.add(cid)
        unknown = [a for a in collection.get("apps") or [] if isinstance(a, str) and a not in seen]
        if unknown:
            warnings.append(f"Koleksiyon {cid}: katalogda olmayan uygulama: {', '.join(unknown)} (atlanır).")
        title = collection.get("title")
        if isinstance(title, dict):
            missing = [lang for lang in languages if not title.get(lang)]
            if missing:
                warnings.append(f"Koleksiyon {cid}: başlık çevirisi eksik: {', '.join(missing)}")

    components = _component_rules(catalog, errors, warnings)
    _requirement_rules(catalog, components, errors, warnings)
    return errors, warnings


# ── Ortak bileşenler ─────────────────────────────────────────

# İçeriği zamanla değişen adresler: özet ertesi gün tutmaz, kuran herkes hata alır.
MUTABLE_URLS = (
    (re.compile(r"github\.com/[^/]+/[^/]+/releases/latest/"), "GitHub 'latest' adresi"),
    (re.compile(r"github\.com/[^/]+/[^/]+/releases/download/latest/"), "'latest' etiketi"),
    (re.compile(r"huggingface\.co/.+/resolve/(?![0-9a-f]{40}/)[^/]+/"), "Hugging Face dalı (revizyon değil)"),
    (re.compile(r"raw\.githubusercontent\.com/[^/]+/[^/]+/(main|master)/"), "dal adresi"),
)


def version_key(text: str) -> tuple:
    """'7.1-20261127' → (7, 1, 20261127); sayı olmayan parçalar sona atılır (kaba ama yeterli)."""
    return tuple(int(part) for part in re.findall(r"\d+", str(text)))


def _component_rules(catalog: dict, errors: list, warnings: list) -> dict:
    components = {}
    for index, component in enumerate(catalog.get("components") or []):
        if not isinstance(component, dict):
            continue
        cid = component.get("id") or f"components/{index}"
        if cid in components:
            errors.append(f"Bileşen {cid}: bu kimlik birden fazla kez geçiyor.")
        components[cid] = component
        seen_versions = set()
        for version in component.get("versions") or []:
            if not isinstance(version, dict):
                continue
            label = version.get("version")
            if label in seen_versions:
                errors.append(f"Bileşen {cid}: {label} sürümü birden fazla kez geçiyor.")
            seen_versions.add(label)
            for platform, builds in (version.get("platforms") or {}).items():
                variants = set()
                for build in builds if isinstance(builds, list) else []:
                    if not isinstance(build, dict):
                        continue
                    where = f"Bileşen {cid} {label} {platform}"
                    variant = build.get("variant") or "standard"
                    if variant in variants:
                        errors.append(f"{where}: '{variant}' çeşidi birden fazla kez geçiyor.")
                    variants.add(variant)
                    _build_rules(where, build, errors, warnings)
    return components


def _build_rules(where: str, build: dict, errors: list, warnings: list):
    placed = set()
    for file in build.get("files") or []:
        if not isinstance(file, dict):
            continue
        url = file.get("url") or ""
        for pattern, what in MUTABLE_URLS:
            if pattern.search(url):
                errors.append(f"{where}: içeriği değişebilen adres ({what}): {url}")
        for key in ("path", "into"):
            if ".." in str(file.get(key) or "").split("/"):
                errors.append(f"{where}: {key} içinde '..' olamaz.")
        if file.get("unpack"):
            if file.get("path"):
                warnings.append(f"{where}: arşivde 'path' kullanılmaz ('into' kullanın): {url}")
        else:
            if file.get("into") or file.get("strip") or file.get("only"):
                warnings.append(f"{where}: arşiv olmayan dosyada into/strip/only yok sayılır: {url}")
            placed.add(file.get("path") or url.rstrip("/").rsplit("/", 1)[-1].split("?", 1)[0])
    archives = any(isinstance(f, dict) and f.get("unpack") for f in build.get("files") or [])
    for tool, path in (build.get("tools") or {}).items():
        if ".." in str(path).split("/"):
            errors.append(f"{where}: {tool} yolunda '..' olamaz.")
        elif not archives and path not in placed:
            errors.append(f"{where}: {tool} programı ({path}) dosyalar arasında yok.")


def _requirement_rules(catalog: dict, components: dict, errors: list, warnings: list):
    for index, app in enumerate(catalog.get("apps") or []):
        if not isinstance(app, dict):
            continue
        app_id = app.get("id") or f"apps/{index}"
        seen = set()
        for requirement in app.get("requires") or []:
            if not isinstance(requirement, dict):
                continue
            cid = requirement.get("component")
            if cid in seen:
                errors.append(f"{app_id}: {cid} gereksinimi birden fazla kez geçiyor.")
            seen.add(cid)
            component = components.get(cid)
            if not component:
                errors.append(f"{app_id}: katalogda olmayan bileşen gerekiyor: {cid}")
                continue
            versions = [v for v in component.get("versions") or [] if isinstance(v, dict)]
            labels = [v.get("version") for v in versions]
            if requirement.get("version") and requirement["version"] not in labels:
                errors.append(f"{app_id}: {cid} bileşeninde {requirement['version']} sürümü yok.")
            if requirement.get("min") and not any(version_key(label) >= version_key(requirement["min"])
                                                  for label in labels):
                warnings.append(f"{app_id}: {cid} bileşeninde {requirement['min']} ya da daha yeni sürüm yok.")
            if requirement.get("variant"):
                found = any((b.get("variant") or "standard") == requirement["variant"]
                            for v in versions for builds in (v.get("platforms") or {}).values()
                            for b in builds if isinstance(b, dict))
                if not found:
                    errors.append(f"{app_id}: {cid} bileşeninde '{requirement['variant']}' çeşidi yok.")
            license_ = component.get("license") or {}
            if license_.get("closed_source") is False:
                warnings.append(f"{app_id}: {cid} lisansı ({license_.get('name')}) kapalı kaynak bir "
                                f"uygulamada kullanılamayabilir.")
            if (license_.get("accept") or license_.get("commercial") is False) and not requirement.get("optional"):
                warnings.append(f"{app_id}: {cid} ticari olmayan/kabul gerektiren bir lisansla zorunlu; "
                                f"isteğe bağlı olmalı.")


def _media_paths(app: dict):
    media = app.get("media") if isinstance(app.get("media"), dict) else {}
    for key in ("logo", "cover"):
        if isinstance(media.get(key), str):
            yield media[key]
    for shots in (media.get("screenshots") or {}).values() if isinstance(media.get("screenshots"), dict) else []:
        for shot in shots if isinstance(shots, list) else []:
            url = shot.get("url") if isinstance(shot, dict) else shot
            if isinstance(url, str):
                yield url


def main(path: str) -> int:
    catalog_path = Path(path)
    try:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as ex:
        print(f"{path}: okunamadı: {ex}")
        return 1
    errors = schema_errors(catalog)
    rule_errors, warnings = rule_errors_and_warnings(catalog, catalog_path.resolve().parent)
    errors += rule_errors

    in_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    for message in warnings:
        print(f"::warning title=Katalog::{message}" if in_actions else f"uyarı: {message}")
    for message in errors:
        print(f"::error title=Katalog::{message}" if in_actions else f"HATA: {message}")
    apps = len(catalog.get("apps") or []) if isinstance(catalog, dict) else 0
    components = len(catalog.get("components") or []) if isinstance(catalog, dict) else 0
    print(f"{path}: {apps} uygulama, {components} bileşen, {len(errors)} hata, {len(warnings)} uyarı")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "catalog.json"))
