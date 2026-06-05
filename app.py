import os
import re
import json
import requests
import httpx
import time
import logging
import urllib.parse
from bs4 import BeautifulSoup
from groq import Groq
from dotenv import load_dotenv
from flask import Flask, request, jsonify

# Clear existing logging handlers to ensure our basicConfig takes effect
for handler in logging.root.handlers[:]:
    logging.root.removeHandler(handler)

# Configure basic logging with detailed timestamps
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logging.getLogger().setLevel(logging.INFO)

# Load environment variables
env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".env"))
load_dotenv(env_path, override=True)

# Verify GROQ_API_KEY exists before creating the client
groq_key = os.getenv("GROQ_API_KEY")
groq_client = None
current_groq_key = None

if groq_key and groq_key.strip() != "" and groq_key.strip() != "your_groq_api_key_here":
    logging.info("GROQ_API_KEY found.")
    try:
        # Pass custom http_client to bypass the proxies wrapper bug in the SDK
        groq_client = Groq(
            api_key=groq_key,
            http_client=httpx.Client()
        )
        current_groq_key = groq_key
        logging.info("Groq client initialized successfully.")
    except Exception as e:
        groq_client = None
        current_groq_key = None
        logging.error(f"Failed to initialize Groq client: {e}")
else:
    logging.warning(f"Groq API key is missing. Please configure GROQ_API_KEY in your environment or inside the .env file located at: {env_path}")

# Initialize Flask app, configuring static folder
app = Flask(__name__, static_url_path='/static', static_folder='static')

# Helper to clean up non-printable and binary characters from scraped text
def clean_text(text):
    # Remove all non-printable/control characters except standard whitespace
    cleaned = "".join(ch for ch in text if ch.isprintable() or ch in ['\n', '\r', '\t'])
    # Replace multiple consecutive newlines with a single newline
    cleaned = re.sub(r'\n+', '\n', cleaned)
    # Replace multiple consecutive spaces/tabs with a single space
    cleaned = re.sub(r'[ \t]+', ' ', cleaned)
    return cleaned.strip()

# Node 1: Scraper
def scrape_url(url):
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
        'Accept-Language': 'en-US,en;q=0.9',
        'Connection': 'keep-alive',
        'Upgrade-Insecure-Requests': '1',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'none',
        'Sec-Fetch-User': '?1',
        'Cache-Control': 'max-age=0'
    }
    
    max_retries = 3
    timeout = 15
    last_error_msg = ""
    
    for attempt in range(max_retries):
        try:
            logging.info(f"Scraping attempt {attempt + 1}/{max_retries} for {url}")
            response = requests.get(url, headers=headers, timeout=timeout)
            
            if response.status_code == 403:
                logging.warning(f"403 Forbidden on {url}. Attempting fallback extraction.")
            elif response.status_code == 404:
                raise ValueError("Website not found (404 Error). Please check the URL and try again.")
            else:
                response.raise_for_status()
                
            soup = BeautifulSoup(response.text, "html.parser")
            
            # Clean up unwanted tags
            for script in soup(["script", "style", "noscript", "iframe"]):
                script.extract()
                
            text = soup.get_text(separator="\n", strip=True)
            
            # Check for standard blocking signatures before fallback
            lower_text = text.lower()
            block_signals = ["access denied", "cloudflare", "attention required", "security check", "blocked"]
            if any(sig in lower_text for sig in block_signals) and (response.status_code in [403, 503] or len(text) < 300):
                logging.warning(f"Blocking page detected. Text preview: {text[:200]}")
                if response.status_code == 403:
                    raise ValueError("Access Denied (403 Forbidden). The website is actively blocking scrapers.")
                raise ValueError("This website is blocking automated scraper access (e.g. Cloudflare or server-side firewall).")
            
            # Fallback Strategy: If text is empty or blocked
            if not text or len(text) < 50 or response.status_code == 403:
                logging.info("Main content is empty or blocked. Using fallback strategy (meta tags).")
                fallback_text = []
                
                title_tag = soup.find('title')
                if title_tag and title_tag.string:
                    fallback_text.append(f"Title: {title_tag.string}")
                    
                meta_desc = soup.find('meta', attrs={'name': 'description'})
                if meta_desc and meta_desc.get('content'):
                    fallback_text.append(f"Description: {meta_desc.get('content')}")
                
                og_title = soup.find('meta', property='og:title')
                if og_title and og_title.get('content'):
                    fallback_text.append(f"OG Title: {og_title.get('content')}")
                    
                og_desc = soup.find('meta', property='og:description')
                if og_desc and og_desc.get('content'):
                    fallback_text.append(f"OG Description: {og_desc.get('content')}")
                
                if fallback_text:
                    text = "\n".join(fallback_text)
                else:
                    if response.status_code == 403:
                        raise ValueError("Access Denied (403 Forbidden). The website is actively blocking scrapers and no meta information could be extracted.")
                    raise ValueError("The webpage appears to be empty or requires JavaScript to render. No readable text found.")
            
            return clean_text(text)[:3000] # Clean and truncate to save tokens
            
        except requests.exceptions.Timeout:
            last_error_msg = "Connection timed out. The server took too long to respond."
            logging.error(f"Timeout error on attempt {attempt + 1}")
        except requests.exceptions.ConnectionError:
            last_error_msg = "Failed to connect to the website. Please check the URL or your internet connection."
            logging.error(f"Connection error on attempt {attempt + 1}")
        except ValueError as ve:
            logging.error(f"Validation Error: {str(ve)}")
            raise ve
        except Exception as e:
            last_error_msg = f"An unexpected error occurred while fetching the website: {str(e)}"
            logging.error(f"Unexpected error on attempt {attempt + 1}: {str(e)}")
            
        if attempt < max_retries - 1:
            time.sleep(2 ** attempt)
            
    raise ValueError(f"Scraping failed after {max_retries} attempts. Last error: {last_error_msg}")

# General Groq Calling Function
def call_groq(messages_or_prompt, require_json=False):
    global groq_client, current_groq_key
    
    # Reload env dynamically to pick up any changes
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".env"))
    load_dotenv(env_path, override=True)
    groq_key = os.getenv("GROQ_API_KEY")
    
    if not groq_key or groq_key.strip() == "" or groq_key.strip() == "your_groq_api_key_here":
        raise ValueError("Groq API key is missing or client is not configured correctly. Please configure GROQ_API_KEY in your environment or .env file.")
        
    if not groq_client or current_groq_key != groq_key:
        try:
            groq_client = Groq(
                api_key=groq_key,
                http_client=httpx.Client()
            )
            current_groq_key = groq_key
        except Exception as e:
            raise ValueError(f"Failed to initialize Groq client: {e}")

    models_to_try = [
        'llama-3.3-70b-versatile',
        'qwen/qwen3-32b',
        'llama-3.1-8b-instant'
    ]
    
    max_retries = 3
    timeout = 15.0
    last_error = None
    
    if isinstance(messages_or_prompt, list):
        messages = messages_or_prompt
    else:
        messages = [{"role": "user", "content": messages_or_prompt}]
        
    for model_name in models_to_try:
        for attempt in range(max_retries):
            try:
                logging.info(f"Attempting Groq generation with model: {model_name} (Attempt {attempt+1}/{max_retries})")
                kwargs = {
                    "messages": messages,
                    "model": model_name,
                    "timeout": timeout
                }
                if require_json:
                    kwargs["response_format"] = {"type": "json_object"}
                    
                response = groq_client.chat.completions.create(**kwargs)
                return response.choices[0].message.content.strip()
            except Exception as e:
                # If strict JSON mode failed, retry without JSON mode to get raw string
                if require_json and ("json_validate_failed" in str(e) or "400" in str(e)):
                    try:
                        logging.warning(f"Groq strict JSON validation failed for {model_name}. Retrying WITHOUT strict JSON mode...")
                        kwargs_no_json = {
                            "messages": messages,
                            "model": model_name,
                            "timeout": timeout
                        }
                        response = groq_client.chat.completions.create(**kwargs_no_json)
                        return response.choices[0].message.content.strip()
                    except Exception as retry_err:
                        logging.error(f"Retry without JSON mode failed: {retry_err}")
                
                logging.warning(f"Groq Model {model_name} failed on attempt {attempt+1}: {str(e)}")
                last_error = str(e)
                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)
                    
    logging.error("All Groq models and retries failed.")
    raise ValueError(f"Groq API call failed. Last error: {last_error}")

# Helpers for JSON cleaning and extraction
def clean_json_string(text):
    cleaned = text.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    return cleaned.strip()

def extract_json_block(text):
    try:
        start_idx = text.find('{')
        end_idx = text.rfind('}')
        if start_idx != -1 and end_idx != -1:
            json_str = text[start_idx:end_idx+1]
            return json.loads(json_str)
    except Exception as e:
        logging.error(f"Error extracting JSON block: {e}")
    return None

# Helper to recursively find a key in nested lists/dicts
def find_key_recursive(data, target_key):
    if isinstance(data, dict):
        for k, v in data.items():
            if k.lower() == target_key.lower():
                return v
        for k, v in data.items():
            result = find_key_recursive(v, target_key)
            if result is not None:
                return result
    elif isinstance(data, list):
        for item in data:
            result = find_key_recursive(item, target_key)
            if result is not None:
                return result
    return None

# Flatten structured objects (dicts/lists) to string
def flatten_to_string(value):
    if isinstance(value, dict):
        parts = []
        for k, v in value.items():
            k_clean = k.replace('_', ' ').title()
            if isinstance(v, list):
                parts.append(f"{k_clean}: {', '.join(map(str, v))}")
            else:
                parts.append(f"{k_clean}: {v}")
        return ". ".join(parts)
    elif isinstance(value, list):
        return ", ".join(map(str, value))
    elif value is not None:
        return str(value).strip()
    return ""

# Step 2, 3, 4: Unified Groq Marketing Campaign Generation
def generate_unified_marketing_package(scraped_content):
    system_prompt = "You are an expert AI Auto-Marketer and Creative Director. Your job is to analyze the scraped website text and build a customized, targeted marketing campaign package. You must return your response in the requested JSON format, with no extra conversational text, no markdown code block wrappers (like ```json), and no introductory remarks. Output ONLY a valid JSON object."
    
    user_prompt = f"""Analyze the scraped website text and build a customized, highly specific marketing package. 
Avoid generic business, tech, or cybersecurity captions/themes unless the website text explicitly supports them.
Use the website context to extract details and build a caption that is unique to the brand.

You must return a valid JSON object with the following structure:
{{
  "company_name": "[Extracted name of the company or website owner. If not clear, extract from URL or text]",
  "product_category": "[Specific category of product or service, e.g., CRM Software, Specialty Coffee, Sustainable Fashion, Local Grocery]",
  "key_offerings": "[Comma-separated list of 3-4 specific features, services, or products offered]",
  "brand_message": "[The core value proposition or brand message]",
  "website_summary": "[A concise, 1-2 sentence summary of what this website/company actually does based on the text]",
  "brand_analysis": {{
    "brand_personality": "[Describe the voice and tone, e.g. playful, elite, professional, organic]",
    "color_palette": "[Suggested hex color palette of 3-5 colors suitable for this brand]",
    "visual_mood": "[Aesthetic visual mood, e.g. minimalist modern, rustic cozy, colorful high-energy]"
  }},
  "caption": "[A highly compelling, customized marketing caption. This caption MUST naturally mention the company name and product category, and MUST be EXACTLY 2 sentences long. Do not include URLs, placeholders, or hashtags. Keep it clean, direct, and focused on the brand's unique offering.]",
  "image_prompt": "[A highly detailed, descriptive, and vivid visual prompt for an image generator (FLUX/Stable Diffusion). Describe the scene, composition, style (e.g. photo, illustration), premium lighting, and color palette. It MUST reflect the company's category, brand personality, and visual mood. CRITICAL: Do not request any text, words, or letters inside the image.]"
}}

Scraped Website Text:
{scraped_content}"""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt}
    ]
    
    response_text = ""
    parsed_data = None
    try:
        response_text = call_groq(messages, require_json=True)
        logging.info(f"Unified package raw response: {repr(response_text)}")
        cleaned = clean_json_string(response_text)
        parsed_data = json.loads(cleaned)
    except Exception as e:
        logging.error(f"Failed to parse unified marketing package JSON: {e}")
        if response_text:
            parsed_data = extract_json_block(response_text)
        
    if not parsed_data:
        parsed_data = {}
        
    brand_analysis = parsed_data.get("brand_analysis")
    if not isinstance(brand_analysis, dict):
        brand_analysis = {
            "brand_personality": "Professional and modern",
            "target_audience": "General consumers and businesses",
            "marketing_style": "Direct, value-oriented",
            "color_palette": "Deep Blue (#0F172A), Cool Gray (#94A3B8)",
            "visual_mood": "Clean, minimalist, professional"
        }
        
    caption = parsed_data.get("caption")
    caption_str = flatten_to_string(caption)
    if not caption_str or caption_str.strip() == "":
        caption_str = "Discover customized solutions and services designed to elevate your brand. Contact us today to learn how our expert team can help you succeed."
        
    image_prompt = parsed_data.get("image_prompt")
    image_prompt_str = flatten_to_string(image_prompt)
    if not image_prompt_str or image_prompt_str.strip() == "":
        image_prompt_str = f"A professional, premium banner with modern design elements, clean styling, and a harmonious color scheme matching {brand_analysis.get('visual_mood', 'modern branding')}."
        
    company_name = flatten_to_string(parsed_data.get("company_name")) or "Unknown Brand"
    product_category = flatten_to_string(parsed_data.get("product_category")) or "Unknown Category"
    key_offerings = flatten_to_string(parsed_data.get("key_offerings")) or "Unknown Offerings"
    brand_message = flatten_to_string(parsed_data.get("brand_message")) or "Unknown Message"
    website_summary = flatten_to_string(parsed_data.get("website_summary")) or "Unknown Summary"
        
    return {
        "brand_analysis": brand_analysis,
        "caption": caption_str.strip(),
        "image_prompt": image_prompt_str.strip(),
        "company_name": company_name,
        "product_category": product_category,
        "key_offerings": key_offerings,
        "brand_message": brand_message,
        "website_summary": website_summary
    }

# Step 5: Image Generation API (Cascading fallbacks)
def generate_image_from_api(prompt):
    # Dynamically reload env to pick up keys
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".env"))
    load_dotenv(env_path, override=True)
    
    fal_key = os.getenv("FAL_KEY")
    hf_token = os.getenv("HF_TOKEN") or os.getenv("HF_API_TOKEN")
    
    # 1. Try Fal.ai
    if fal_key and fal_key.strip() != "":
        logging.info("Attempting image generation via Fal.ai...")
        try:
            url = "https://fal.run/fal-ai/flux/schnell"
            headers = {
                "Authorization": f"Key {fal_key.strip()}",
                "Content-Type": "application/json"
            }
            payload = {"prompt": prompt}
            response = requests.post(url, headers=headers, json=payload, timeout=25)
            if response.status_code == 200:
                data = response.json()
                img_url = data.get("images", [{}])[0].get("url")
                if img_url:
                    img_response = requests.get(img_url, timeout=15)
                    if img_response.status_code == 200:
                        logging.info("Fal.ai image generation succeeded.")
                        return img_response.content
            else:
                logging.error(f"Fal.ai returned status {response.status_code}: {response.text}")
        except Exception as e:
            logging.error(f"Fal.ai image generation failed: {e}")
            
    # 2. Try Hugging Face Inference API
    if hf_token and hf_token.strip() != "":
        logging.info("Attempting image generation via Hugging Face...")
        try:
            url = "https://api-inference.huggingface.co/models/black-forest-labs/FLUX.1-schnell"
            headers = {"Authorization": f"Bearer {hf_token.strip()}"}
            payload = {"inputs": prompt}
            response = requests.post(url, headers=headers, json=payload, timeout=25)
            if response.status_code == 200 and 'image' in response.headers.get('Content-Type', ''):
                logging.info("Hugging Face image generation succeeded.")
                return response.content
            else:
                logging.error(f"Hugging Face returned status {response.status_code}: {response.text}")
        except Exception as e:
            logging.error(f"Hugging Face image generation failed: {e}")
            
    # 3. Try Pollinations.ai as free fallback
    logging.info("Attempting image generation via Pollinations.ai...")
    try:
        encoded_prompt = urllib.parse.quote(prompt)
        pollinations_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&nologo=true"
        response = requests.get(pollinations_url, timeout=25)
        if response.status_code == 200:
            logging.info("Pollinations.ai image generation succeeded.")
            return response.content
        else:
            logging.error(f"Pollinations.ai returned status {response.status_code}: {response.text}")
    except Exception as e:
        logging.error(f"Pollinations.ai image generation failed: {e}")
        
    # 4. Try Unsplash as failsafe fallback
    logging.info("Falling back to Unsplash stock photo...")
    try:
        fallback_url = "https://images.unsplash.com/photo-1460925895917-afdab827c52f?w=1024&auto=format&fit=crop"
        response = requests.get(fallback_url, timeout=15)
        if response.status_code == 200:
            logging.info("Unsplash fallback image retrieved successfully.")
            return response.content
    except Exception as e:
        logging.error(f"Unsplash fallback image failed: {e}")
        
    # Create a simple 1x1 black pixel PNG fallback if absolutely everything fails
    logging.error("All image retrieval failed, using 1x1 empty PNG.")
    return b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x01\x00\x00\x0c\x00\x01\x12\x08\xc1\x8f\x0b\x00\x00\x00\x00IEND\xaeB`\x82'

@app.route('/api/process', methods=['POST'])
def process_pipeline():
    data = request.get_json()
    url = data.get('website_url')
    
    if not url:
        return jsonify({"detail": "website_url is required"}), 400

    try:
        # Step 1: Website Scraping
        logging.info("Step 1: Scraping website content...")
        scraped_content = scrape_url(url)
        logging.info(f"Scraped content preview: {repr(scraped_content[:200])}")
        
        # Step 2-4: Unified Groq Generation
        logging.info("Step 2-4: Performing Brand, Caption, and Image Prompt Generation via unified Groq API call...")
        package = generate_unified_marketing_package(scraped_content)
        
        brand_analysis = package.get("brand_analysis", {})
        caption = package.get("caption", "")
        image_prompt = package.get("image_prompt", "")
        
        # Extracted brand information
        company_name = package.get("company_name", "Unknown Brand")
        product_category = package.get("product_category", "Unknown Category")
        key_offerings = package.get("key_offerings", "Unknown Offerings")
        brand_message = package.get("brand_message", "Unknown Message")
        website_summary = package.get("website_summary", "Unknown Summary")
        
        # Step 5: Image Generation API
        logging.info("Step 5: Calling image generation API...")
        image_bytes = generate_image_from_api(image_prompt)
        
        # Save caption and image to local files
        logging.info("Saving generated campaign materials to disk...")
        try:
            # Save to root folder
            with open("caption.txt", 'w', encoding="utf-8") as f:
                f.write(caption)
                
            with open("generated_image.png", 'wb') as f:
                f.write(image_bytes)
                
            # Copy to static directory so browser can fetch it
            static_dir = os.path.join(os.path.dirname(__file__), "static")
            os.makedirs(static_dir, exist_ok=True)
            
            with open(os.path.join(static_dir, "caption.txt"), 'w', encoding="utf-8") as f:
                f.write(caption)
                
            with open(os.path.join(static_dir, "generated_image.png"), 'wb') as f:
                f.write(image_bytes)
                
            files_saved = True
            logging.info("Local files saved successfully as caption.txt and generated_image.png.")
        except Exception as file_err:
            logging.error(f"Failed to save local campaign files: {file_err}")
            files_saved = False

        # Return results to client
        return jsonify({
            "brand_analysis": brand_analysis,
            "caption": caption,
            "image_prompt": image_prompt,
            "image_url": "/static/generated_image.png",
            "files_saved": files_saved,
            "company_name": company_name,
            "product_category": product_category,
            "key_offerings": key_offerings,
            "brand_message": brand_message,
            "website_summary": website_summary
        })
        
    except ValueError as e:
        # User-friendly validation errors
        logging.error(f"Validation failure: {e}")
        return jsonify({"detail": str(e)}), 400
    except Exception as e:
        # Fallback unexpected errors
        logging.exception("Unexpected error in process_pipeline")
        return jsonify({"detail": f"An unexpected pipeline error occurred: {str(e)}"}), 500

@app.route('/')
def serve_home():
    return app.send_static_file('index.html')

if __name__ == '__main__':
    app.run(host='127.0.0.1', port=8000, debug=True, use_reloader=False)
