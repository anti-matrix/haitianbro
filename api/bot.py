import os
import json
import requests
from requests_oauthlib import OAuth1
from groq import Groq
from vercel_kv import VercelKV

# Load example tweets
with open("data/continj.json", "r", encoding="utf-8") as f:
    data = json.load(f)
EXAMPLE_TWEETS = [item["content"] for item in data["replies"] if item["content"].strip()]
EXAMPLE_TWEETS = list({t for t in EXAMPLE_TWEETS if len(t) > 10})

# Groq client
groq_client = Groq(api_key=os.environ["GROQ_API_KEY"])

def generate_response(original_tweet_text=None):
    examples = "\n\n".join([f"Exemplo {i+1}: {t[:200]}" for i, t in enumerate(EXAMPLE_TWEETS[:30])])
    prompt = f"""
Você é um bot que imita perfeitamente o estilo de escrita do usuário @tj70555083.
Abaixo estão exemplos reais dos tweets dele.

{examples}

REGRAS:
1. Gere texto entre 20 e 260 caracteres.
2. Copie exatamente o tom, vocabulário, pontuação e estrutura dos exemplos.
3. NUNCA use linguagem formal – seja direto, agressivo ou sarcástico.
4. NUNCA adicione meta‑comentários.
{"Reaja ao tweet original: " + original_tweet_text if original_tweet_text else "Crie um tweet genérico no estilo do usuário."}

TWEET GERADO:
"""
    response = groq_client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.6,
        max_tokens=120,
        top_p=0.9
    )
    generated = response.choices[0].message.content.strip()
    return generated[:260]

# X API with OAuth 1.0a
def get_user_id(username):
    url = f"https://api.twitter.com/2/users/by/username/{username}"
    auth = OAuth1(
        os.environ["X_API_KEY"],
        os.environ["X_API_SECRET"],
        os.environ["X_ACCESS_TOKEN"],
        os.environ["X_ACCESS_TOKEN_SECRET"]
    )
    resp = requests.get(url, auth=auth)
    if resp.status_code != 200:
        raise Exception(f"User lookup failed: {resp.text}")
    return resp.json()["data"]["id"]

def get_user_tweets(user_id, max_results=5):
    url = f"https://api.twitter.com/2/users/{user_id}/tweets"
    auth = OAuth1(
        os.environ["X_API_KEY"],
        os.environ["X_API_SECRET"],
        os.environ["X_ACCESS_TOKEN"],
        os.environ["X_ACCESS_TOKEN_SECRET"]
    )
    params = {"max_results": max_results, "tweet.fields": "created_at"}
    resp = requests.get(url, auth=auth, params=params)
    if resp.status_code != 200:
        raise Exception(f"Tweets fetch failed: {resp.text}")
    return resp.json().get("data", [])

def post_tweet(text):
    url = "https://api.twitter.com/2/tweets"
    auth = OAuth1(
        os.environ["X_API_KEY"],
        os.environ["X_API_SECRET"],
        os.environ["X_ACCESS_TOKEN"],
        os.environ["X_ACCESS_TOKEN_SECRET"]
    )
    resp = requests.post(url, json={"text": text}, auth=auth)
    if resp.status_code != 201:
        raise Exception(f"Post failed: {resp.text}")
    return resp.json()

# Vercel handler
kv = VercelKV()

def handler(request):
    if request.method != "GET":
        return {"statusCode": 405, "body": "Method not allowed"}
    try:
        target = os.environ["TARGET_USERNAME"]
        user_id = get_user_id(target)
        last_id = kv.get("last_tweet_id") or "0"
        tweets = get_user_tweets(user_id, max_results=5)
        new_tweets = [t for t in tweets if t["id"] > last_id]
        if not new_tweets:
            return {"statusCode": 200, "body": "No new tweets"}
        for tweet in new_tweets:
            original_text = tweet.get("text", "")
            generated = generate_response(original_tweet_text=original_text)
            full_text = f"RT: @{target} {generated}"
            if len(full_text) > 280:
                full_text = full_text[:277] + "..."
            result = post_tweet(full_text)
            print(f"Posted: {result}")
        kv.set("last_tweet_id", new_tweets[0]["id"])
        return {
            "statusCode": 200,
            "body": json.dumps({"processed": len(new_tweets), "last_id": new_tweets[0]["id"]})
        }
    except Exception as e:
        return {"statusCode": 500, "body": str(e)}