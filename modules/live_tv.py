"""
Module Live TV - Extraction des chaînes TV en direct
"""

import requests
from bs4 import BeautifulSoup
import re
from urllib.parse import urlparse

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://fstv.fun/"
}

def extract_player_with_redirect(url):
    """Suit les redirections et extrait le lien du player"""
    try:
        resp = requests.get(url, timeout=15)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        result = {}
        
        # Vérifier si c'est une page de redirection
        redirect_button = soup.select_one("button[onclick*='window.open']")
        
        if redirect_button:
            onclick = redirect_button.get('onclick', '')
            match = re.search(r"window\\.open\\((['\"]?)((?:(?!\1).)*)\\1,\\s*\\1_blank\\1\\)", onclick)
            
            if match:
                redirect_url = match.group(2)
                
                try:
                    resp2 = requests.get(redirect_url, timeout=15)
                    soup2 = BeautifulSoup(resp2.text, "html.parser")
                    
                    iframe = soup2.select_one("iframe#iframe")
                    
                    if iframe:
                        src = iframe.get('src')
                        if src:
                            if src.startswith('//'):
                                src = 'https:' + src
                            elif src.startswith('/') and redirect_url:
                                parsed_url = urlparse(redirect_url)
                                base_domain = f"{parsed_url.scheme}://{parsed_url.netloc}"
                                src = base_domain + src
                            
                            result['player_url'] = src
                            id_match = re.search(r'id=(\d+)', src)
                            if id_match:
                                result['stream_id'] = id_match.group(1)
                            return result
                except:
                    pass
        else:
            # Pas de redirection, chercher iframe direct
            iframe = soup.select_one("iframe#iframe")
            
            if iframe:
                src = iframe.get('src')
                if src:
                    if src.startswith('//'):
                        src = 'https:' + src
                    elif src.startswith('/') and url:
                        parsed_url = urlparse(url)
                        base_domain = f"{parsed_url.scheme}://{parsed_url.netloc}"
                        src = base_domain + src
                    
                    result['player_url'] = src
                    id_match = re.search(r'id=(\d+)', src)
                    if id_match:
                        result['stream_id'] = id_match.group(1)
                    return result
        
        return None
    except:
        return None

def extract_all_channels(url="https://fstv.fun/"):
    """Extrait toutes les chaînes TV disponibles"""
    try:
        resp = requests.get(url, timeout=15)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        channels = []
        categories = {}
        
        for sect in soup.select("div.sect"):
            category_link = sect.select_one(".st-capt")
            if category_link:
                category_name = category_link.get_text(strip=True).replace("Chaines", "").strip()
                
                category_channels = []
                
                for short in sect.select("div.short"):
                    link_tag = short.select_one("a.short-poster")
                    title_tag = short.select_one(".short-title")
                    img_tag = short.select_one("img")
                    
                    if link_tag and title_tag:
                        href = link_tag.get('href')
                        title = title_tag.get_text(strip=True)
                        logo = img_tag.get('src') if img_tag else None
                        
                        newsid_match = re.search(r'newsid=(\d+)', href)
                        extracted_newsid = newsid_match.group(1) if newsid_match else None
                        
                        channel_page_url = href
                        
                        player_details = extract_player_with_redirect(channel_page_url)
                        
                        player_url_final = None
                        newsid_final = extracted_newsid
                        
                        if player_details and 'player_url' in player_details:
                            player_url_from_redirect = player_details['player_url']
                            stream_id_from_redirect = player_details.get('stream_id')
                            
                            if stream_id_from_redirect:
                                newsid_final = stream_id_from_redirect
                                player_url_final = player_url_from_redirect
                            else:
                                if newsid_final:
                                    player_url_final = f"https://fstv.fun/player/fsplayer.php?id={newsid_final}"
                                else:
                                    player_url_final = player_url_from_redirect
                        elif newsid_final:
                            player_url_final = f"https://fstv.fun/player/fsplayer.php?id={newsid_final}"
                        
                        channel_info = {
                            "name": title,
                            "url": channel_page_url,
                            "newsid": newsid_final,
                            "logo": f"https://fstv.fun{logo}" if logo and logo.startswith('/') else logo,
                            "category": category_name,
                            "player_url": player_url_final
                        }
                        
                        channels.append(channel_info)
                        category_channels.append(channel_info)
                
                categories[category_name] = category_channels
        
        return {
            "total": len(channels),
            "categories": categories,
            "all_channels": channels
        }
    except Exception as e:
        return {"error": str(e)}

def extract_channel_player(channel_url):
    """Extrait le player d'une chaîne spécifique"""
    try:
        player_details = extract_player_with_redirect(channel_url)
        
        if player_details:
            return {
                "url": channel_url,
                "player_url": player_details.get('player_url'),
                "stream_id": player_details.get('stream_id')
            }
        
        return None
    except Exception as e:
        return {"error": str(e)}
