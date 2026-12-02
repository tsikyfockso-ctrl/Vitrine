import os
import json
import requests
import time
import hmac
import hashlib
from deep_translator import GoogleTranslator

APP_KEY = os.environ.get("ALIEXPRESS_APP_KEY", "563416")
APP_SECRET = os.environ.get("ALIEXPRESS_APP_SECRET", "jOi5enXuZsi61zoOXquzKTqitPDyCCH8")

# Optionnel : si vous avez un refresh_token, le script peut rafraîchir le token sans intervention manuelle
REFRESH_TOKEN = os.environ.get("ALIEXPRESS_REFRESH_TOKEN", "")
CURRENT_ACCESS_TOKEN = os.environ.get("ALIEXPRESS_ACCESS_TOKEN", "")

ALIEXPRESS_BASE_URL = os.environ.get("ALIEXPRESS_BASE_URL", "https://api-sg.aliexpress.com/rest").rstrip("/")
ALIEXPRESS_API_PATH = os.environ.get("ALIEXPRESS_API_PATH", "aliexpress.solution.product.list.get")

MOTS_CLES_RECHERCHE = ["Women Dress", "Lady Dress", "Women clothing"]
OUTPUT_FILE = "update_aliexpress_stock.json"


def generer_signature_hmac_officielle(api_path, params, secret):
    cleaned_params = {str(k): str(v) for k, v in params.items() if k != "sign" and v is not None and str(v) != ""}
    sorted_keys = sorted(cleaned_params.keys())
    query_string = api_path + "".join([f"{k}{cleaned_params[k]}" for k in sorted_keys])
    hmac_obj = hmac.new(secret.encode("utf-8"), query_string.encode("utf-8"), hashlib.sha256)
    return hmac_obj.hexdigest().upper()


def rafraichir_access_token_si_possible():
    """Tente d'obtenir un access_token via refresh_token en utilisant uniquement APP_KEY et APP_SECRET."""
    global CURRENT_ACCESS_TOKEN
    if not REFRESH_TOKEN:
        return None

    token_path = "/auth/token/refresh"
    timestamp = str(int(time.time() * 1000))
    payload = {
        "app_key": APP_KEY,
        "refresh_token": REFRESH_TOKEN,
        "timestamp": timestamp,
        "sign_method": "sha256",
    }
    payload["sign"] = generer_signature_hmac_officielle(token_path, payload, APP_SECRET)

    try:
        resp = requests.get(f"{ALIEXPRESS_BASE_URL}{token_path}", params=payload, timeout=20)
        if resp.status_code == 200:
            data = resp.json()
            new_token = data.get("access_token") or data.get("result", {}).get("access_token")
            if new_token:
                CURRENT_ACCESS_TOKEN = new_token
                return new_token
    except Exception as e:
        print(f"⚠️ Rafraîchissement du token impossible : {e}")
    return None


def traduire_texte(texte):
    if not texte:
        return "Nom indisponible"
    try:
        trads = GoogleTranslator(source="auto", target="fr").translate(str(texte).strip())
        return trads if trads else texte
    except Exception:
        return texte


def executer_requete_aliexpress(api_path, extra_params=None, retry_refresh=True):
    timestamp = str(int(time.time() * 1000))
    payload = {
        "app_key": APP_KEY,
        "timestamp": timestamp,
        "format": "json",
        "v": "2.0",
        "sign_method": "sha256",
    }

    # N'ajoute access_token que s'il est disponible
    if CURRENT_ACCESS_TOKEN:
        payload["access_token"] = CURRENT_ACCESS_TOKEN

    if extra_params:
        payload.update({str(k): str(v) for k, v in extra_params.items() if v is not None and str(v).strip() != ""})

    payload["sign"] = generer_signature_hmac_officielle(api_path, payload, APP_SECRET)

    url = f"{ALIEXPRESS_BASE_URL}{api_path}"
    try:
        response = requests.get(url, params=payload, timeout=20)
        print(f"🔍 Requête {api_path} [Statut {response.status_code}] : {response.text[:300]}")
        if response.status_code == 200:
            data = response.json()
            err_code = str(data.get("code") or data.get("error_response", {}).get("code") or "")
            if retry_refresh and ("AccessToken" in err_code or "Token" in err_code) and rafraichir_access_token_si_possible():
                return executer_requete_aliexpress(api_path, extra_params=extra_params, retry_refresh=False)
            return data
    except Exception as e:
        print(f"⚠️ Erreur réseau pour {api_path} : {e}")

    return None


def generate_update_stock_aliexpress_json():
    print("🚀 Interrogation du catalogue AliExpress (sans access_token codé en dur)...")

    if not CURRENT_ACCESS_TOKEN and REFRESH_TOKEN:
        rafraichir_access_token_si_possible()

    produits_existants = {}
    if os.path.exists(OUTPUT_FILE):
        try:
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                old_data = json.load(f)
                if isinstance(old_data, list):
                    for p in old_data:
                        pid = p.get("pid")
                        if pid:
                            produits_existants[pid] = p
        except Exception as e:
            print(f"⚠️ Lecture de {OUTPUT_FILE} impossible : {e}")

    tous_les_produits = produits_existants.copy()
    produits_trouves = 0

    for keyword in MOTS_CLES_RECHERCHE:
        print(f"🔍 Recherche AliExpress pour le mot-clé : '{keyword}'")
        search_response = executer_requete_aliexpress(
            ALIEXPRESS_API_PATH,
            {
                "keywords": keyword,
                "page_no": "1",
                "page_size": "20",
            },
        )
        if not search_response:
            continue

        result_data = search_response.get("result", search_response)
        if not isinstance(result_data, dict):
            continue

        items = (
            result_data.get("products")
            or result_data.get("resultList")
            or result_data.get("data")
            or []
        )
        if isinstance(items, dict):
            items = items.get("product") or items.get("list") or []

        for item in items:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("product_id") or item.get("productId") or item.get("id") or "")
            if not pid:
                continue

            produits_trouves += 1
            nom_original = item.get("subject") or item.get("title") or "Produit AliExpress"
            nom_fr = traduire_texte(nom_original)

            raw_imgs = item.get("images") or item.get("imageUrlList") or item.get("product_images") or []
            images = []
            if isinstance(raw_imgs, list):
                for img in raw_imgs:
                    if isinstance(img, str) and img:
                        images.append(img)
                    elif isinstance(img, dict) and img.get("image_url"):
                        images.append(img["image_url"])
            elif isinstance(item.get("imageUrl"), str) and item.get("imageUrl"):
                images.append(item["imageUrl"])

            prix_base = float(item.get("price") or item.get("salePrice") or item.get("target_sale_price") or 0.0)

            tous_les_produits[pid] = {
                "dropshipping": "AliExpress",
                "pid": pid,
                "nom": nom_fr,
                "prixBase": round(prix_base, 2),
                "images": images,
                "variantes": [
                    {
                        "sku": str(item.get("sku_code") or pid),
                        "vid": pid,
                        "taille": "Standard",
                        "couleur": "Unique",
                        "prix": prix_base,
                        "poids": 0.5,
                        "stock": int(item.get("stock") or 100),
                        "shippingMethodFR": "AliExpress Standard Shipping",
                        "shippingCostFR": 0.0,
                        "shippingMethodUS": "AliExpress Standard Shipping",
                        "shippingCostUS": 0.0,
                    }
                ],
            }

    resultat_final = list(tous_les_produits.values())
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(resultat_final, f, ensure_ascii=False, indent=4)

    print(
        f"🎉 Synchronisation terminée : {len(resultat_final)} produits enregistrés dans "
        f"{OUTPUT_FILE} (Nouveaux: {produits_trouves})"
    )


if __name__ == "__main__":
    generate_update_stock_aliexpress_json()
