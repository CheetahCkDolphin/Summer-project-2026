"""Deploy the Explore More portal to WordPress and sync the primary menu.

Required environment variables:
  WP_USER      WordPress username
  WP_PASSWORD  WordPress password / application password

Optional environment variables:
  WP_SITE_URL  Defaults to https://shastamudda.com
"""

import json
import os
import re
import ssl
import time
import xmlrpc.client
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SITE_URL = os.environ.get("WP_SITE_URL", "https://shastamudda.com").rstrip("/")
WP_XMLRPC = f"{SITE_URL}/xmlrpc.php"
WP_USER = os.environ.get("WP_USER", "")
WP_PASS = os.environ.get("WP_PASSWORD", "")

if not WP_USER or not WP_PASS:
    raise SystemExit("Set WP_USER and WP_PASSWORD environment variables before running.")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTAL_PATH = os.path.join(REPO_ROOT, "explore_more_portal.html")
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wordpress_menu.json")

with open(PORTAL_PATH, "r", encoding="utf-8") as f:
    portal_html = f.read()

with open(CONFIG_PATH, "r", encoding="utf-8") as f:
    menu_cfg = json.load(f)


def make_iframe(url, allow="microphone; autoplay", height=1060):
    return (
        f'<iframe src="{url}" '
        f'style="width: 100%; height: {height}px; border: none; border-radius: 12px; '
        f'box-shadow: 0 8px 30px rgba(0,0,0,0.12);" allow="{allow}"></iframe>'
    )


def main():
    ctx = ssl._create_unverified_context()
    server = xmlrpc.client.ServerProxy(WP_XMLRPC, context=ctx)

    print("1. Uploading explore_more_portal.html to WordPress Media Library...")
    upload = server.wp.uploadFile(0, WP_USER, WP_PASS, {
        "name": "explore_more_portal.html",
        "type": "text/html",
        "bits": xmlrpc.client.Binary(portal_html.encode("utf-8")),
        "overwrite": True,
    })
    portal_url = upload["url"]
    print("   Uploaded:", portal_url)
    time.sleep(1)

    print("2. Updating Explore More and gated service pages...")
    pages = server.wp.getPosts(0, WP_USER, WP_PASS, {"post_type": "page", "number": 50})
    explore_page = next((p for p in pages if p.get("post_name") == "explore-more"), None)
    if explore_page:
        explore_page_id = int(explore_page["post_id"])
        server.wp.editPost(0, WP_USER, WP_PASS, explore_page_id, {
            "post_title": "Explore More",
            "post_name": "explore-more",
            "post_content": make_iframe(portal_url),
            "post_status": "publish",
        })
    else:
        explore_page_id = int(server.wp.newPost(0, WP_USER, WP_PASS, {
            "post_type": "page",
            "post_title": "Explore More",
            "post_name": "explore-more",
            "post_content": make_iframe(portal_url),
            "post_status": "publish",
        }))
    print("   Explore More page ID:", explore_page_id)

    for page_id, service in ((70, "speech"), (157, "funds"), (159, "funds")):
        server.wp.editPost(0, WP_USER, WP_PASS, page_id, {
            "post_content": make_iframe(f"{portal_url}?service={service}"),
            "post_status": "publish",
        })
    print("   Updated gated pages: 70, 157, 159")

    print("3. Syncing WordPress primary navigation menu...")
    session = requests.Session()
    session.verify = False
    login_url = f"{SITE_URL}/wp-login.php"
    session.get(login_url)
    res_login = session.post(login_url, data={
        "log": WP_USER,
        "pwd": WP_PASS,
        "wp-submit": "Log In",
        "redirect_to": f"{SITE_URL}/wp-admin/nav-menus.php",
        "testcookie": "1",
    })

    nonce_match = re.search(r'createNonceMiddleware\(\s*"([a-f0-9]+)"\s*\)', res_login.text)
    if not nonce_match:
        raise RuntimeError("Could not extract WP REST nonce from wp-admin")
    headers = {
        "X-WP-Nonce": nonce_match.group(1),
        "Content-Type": "application/json",
    }

    explore_page_url = f"{SITE_URL}/explore-more/"
    items = session.get(f"{SITE_URL}/wp-json/wp/v2/menu-items?per_page=100", headers=headers).json()
    explore_item = next(
        (it for it in items if it.get("title", {}).get("rendered", "").strip().lower() == "explore more"),
        None,
    )

    if explore_item:
        session.post(f"{SITE_URL}/wp-json/wp/v2/menu-items/{explore_item['id']}", headers=headers, json={
            "title": "Explore More",
            "url": explore_page_url,
            "parent": 0,
            "status": "publish",
        })
        print("   Updated 'Explore More' menu item ID:", explore_item["id"])
    else:
        r = session.post(f"{SITE_URL}/wp-json/wp/v2/menu-items", headers=headers, json={
            "title": "Explore More",
            "url": explore_page_url,
            "menus": menu_cfg["menuId"],
            "parent": 0,
            "status": "publish",
        })
        r.raise_for_status()
        print("   Created 'Explore More' menu item ID:", r.json()["id"])

    # Ensure submenu dropdown items remain removed so Explore More goes straight to login
    for item_id in menu_cfg["menuUpdates"]["removedSubmenuItemIds"]:
        dr = session.delete(f"{SITE_URL}/wp-json/wp/v2/menu-items/{item_id}?force=true", headers=headers)
        if dr.status_code in (200, 404):
            print(f"   Confirmed submenu item {item_id} removed ({dr.status_code})")

    print("Done! Portal live at:", explore_page_url)


if __name__ == "__main__":
    main()
