import os
import json
import requests
from datetime import datetime
from groq import Groq
from vercel_kv import VercelKV  # pip install vercel-kv

# ------------------------------------------------------------
# 1. Load the 95 example tweets (context injection)
# ------------------------------------------------------------
with open("data/continj.json", "r", encoding="utf-8") as f:
    data = json.load(f)
EXAMPLE_TWEETS = [item["content"] for item in data["replies"] if item["content"].strip()]
# Remove duplicates and very short ones
EXAMPLE_TWEETS = list({t for t in EXAMPLE_TWEETS if len(t) > 10})

# ------------------------------------------------------------
# 2. Groq client (same as article_generator.py)
# ------------------------------------------------------------
groq_client = Groq(api_key=os.environ["GROQ_API_KEY"])

def generate_response(original_tweet_text: str = None) -> str:
    """
    Generate a tweet‑like text (< 260 chars) that mimics @tj70555083's style.
    Uses all 95 example tweets as few‑shot context.
    """
    # Prepare few‑shot examples (truncate to fit context window)
    examples = "\n\n".join([f"Exemplo {i+1}: {t[:200]}" for i, t in enumerate(EXAMPLE_TWEETS[:30])])
    
    prompt = f"""
Você é um bot que imita perfeitamente o estilo de escrita do usuário @tj70555083.
Abaixo estão exemplos reais dos tweets dele (conteúdo bruto, sem modificações).

{examples}

REGRAS ABSOLUTAS:
1. Gere um texto curto, **entre 20 e 260 caracteres**.
2. Copie EXATAMENTE o tom, vocabulário, pontuação e estrutura dos exemplos.
3. NUNCA use linguagem formal ou "educada" – seja direto, agressivo ou sarcástico como nos exemplos.
4. NUNCA adicione meta‑comentários ("Eu acho que...", "Baseado nos exemplos...").
5. Se um tweet original for fornecido, reaja a ele de forma natural (concordando, discordando, zoando).
6. NÃO use hashtags, emojis ou marcações (@) a menos que apareçam nos exemplos.

Agora, gere UM ÚNICO TWEET (sem título, sem explicação) no estilo idêntico aos exemplos.
{"Tweet original para reagir: " + original_tweet_text if original_tweet_text else "Não há tweet original – apenas crie um tweet genérico no estilo do usuário."}
TWEET GERADO:
"""
    response = groq_client.chat.completions.create(
        model="llama-3.3-70b-versatile",  # fastest & most coherent
        messages=[{"role": "user", "content": prompt}],
        temperature=0.6,
        max_tokens=120,
        top_p=0.9
    )
    generated = response.choices[0].message.content.strip()
    # Enforce max length
    return generated[:260]

# ------------------------------------------------------------
# 3. X API v2 helpers (OAuth 1.0a)
# ------------------------------------------------------------
def create_x_headers(method, url, params=None, body=None):
    """Generate OAuth 1.0a signature and headers."""
    from requests_oauthlib import OAuth1
    auth = OAuth1(
        os.environ["X_API_KEY"],
        os.environ["X_API_SECRET"],
        os.environ["X_ACCESS_TOKEN"],
        os.environ["X_ACCESS_TOKEN_SECRET"]
    )
    return auth

def get_user_tweets(username, max_results=5):
    """Fetch recent tweets from a user (uses API v2)."""
    # First get user ID
    user_url = f"https://api.twitter.com/2/users/by/username/{username}"
    auth = create_x_headers("GET", user_url)
    user_resp = requests.get(user_url, auth=auth)
    if user_resp.status_code != 200:
        raise Exception(f"User lookup failed: {user_resp.text}")
    user_id = user_resp.json()["data"]["id"]
    
    # Get tweets
    tweets_url = f"https://api.twitter.com/2/users/{user_id}/tweets"
    params = {"max_results": max_results, "tweet.fields": "created_at"}
    auth = create_x_headers("GET", tweets_url, params=params)
    resp = requests.get(tweets_url, auth=auth, params=params)
    if resp.status_code != 200:
        raise Exception(f"Tweets fetch failed: {resp.text}")
    tweets = resp.json().get("data", [])
    return tweets

def post_tweet(text):
    """Post a new tweet from the bot account."""
    url = "https://api.twitter.com/2/tweets"
    auth = create_x_headers("POST", url, body={"text": text})
    resp = requests.post(url, json={"text": text}, auth=auth)
    if resp.status_code != 201:
        raise Exception(f"Post failed: {resp.text}")
    return resp.json()

# ------------------------------------------------------------
# 4. Vercel serverless handler (with KV persistence)
# ------------------------------------------------------------
kv = VercelKV()

def handler(request):
    # Only allow GET (cron trigger)
    if request.method != "GET":
        return {"statusCode": 405, "body": "Method not allowed"}
    
    try:
        # 1. Get last processed tweet ID from KV
        last_id = kv.get("last_tweet_id")
        if not last_id:
            last_id = "0"
        
        # 2. Fetch new tweets from @tj70555083
        target = os.environ["TARGET_USERNAME"]
        tweets = get_user_tweets(target, max_results=5)
        new_tweets = [t for t in tweets if t["id"] > last_id]
        
        if not new_tweets:
            return {"statusCode": 200, "body": "No new tweets"}
        
        # 3. For each new tweet, generate and post a response
        for tweet in new_tweets:
            original_text = tweet.get("text", "")
            # Generate mimic text (with reaction context)
            generated = generate_response(original_tweet_text=original_text)
            full_text = f"RT: @{target} {generated}"
            # Trim to 280 chars if needed
            if len(full_text) > 280:
                full_text = full_text[:277] + "..."
            
            # Post the tweet
            result = post_tweet(full_text)
            print(f"Posted: {result}")
        
        # 4. Update last processed ID
        kv.set("last_tweet_id", new_tweets[0]["id"])
        
        return {
            "statusCode": 200,
            "body": json.dumps({"processed": len(new_tweets), "last_id": new_tweets[0]["id"]})
        }
    
    except Exception as e:
        return {"statusCode": 500, "body": str(e)}