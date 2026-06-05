import os
import requests
from bs4 import BeautifulSoup
import google.generativeai as genai
from openai import OpenAI
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Configure APIs
# Ensure GEMINI_API_KEY and OPENAI_API_KEY are set in your .env file
genai.configure(api_key=os.getenv("AIzaSyABWZu6NPflAIb8WZsNW6FLIypzQVgJOMQ"))

# Create OpenAI client (requires OPENAI_API_KEY environment variable)
try:
    openai_client = OpenAI(api_key=os.getenv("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"))
except Exception as e:
    openai_client = None
    print(f"Warning: OpenAI client could not be initialized: {e}")

# 1. Scraper
def scrape_url(url):
    print(f"Scraping URL: {url}")
    # Add a user-agent to avoid basic blocks
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'}
    response = requests.get(url, headers=headers)
    response.raise_for_status()
    
    soup = BeautifulSoup(response.content, "html.parser")
    
    # Remove script and style elements
    for script in soup(["script", "style"]):
        script.extract()
        
    # Extract text
    text = soup.get_text(separator="\n", strip=True)
    return text

# 2. Caption Generator
def generate_caption(scraped_content):
    print("Generating Caption...")
    model = genai.GenerativeModel('gemini-1.5-flash')
    prompt = f"""You are an expert digital marketer.

Analyze the following website content and create a compelling marketing caption.

Requirements:
- Maximum 2 sentences
- Professional and persuasive
- Highlight the key value proposition
- Make it suitable for social media marketing
- No hashtags
- No emojis

Website Content:
{scraped_content}

Output only the caption."""
    response = model.generate_content(prompt)
    return response.text.strip()

# 3. Brand Analyzer + Prompt Generator
def generate_image_prompt(scraped_content):
    print("Generating Image Prompt...")
    model = genai.GenerativeModel('gemini-1.5-flash')
    prompt = f"""You are an expert brand strategist and AI image prompt engineer.

Analyze the website content and determine:
- Brand personality
- Target audience
- Product/service category
- Visual style
- Marketing mood
- Preferred colors

Then generate a highly detailed image-generation prompt for a professional marketing advertisement.

The prompt must include:
- Main subject
- Background/environment
- Lighting
- Camera angle
- Colors
- Branding style
- Marketing atmosphere
- Ultra realistic details
- Commercial poster quality
- 4K resolution

Website Content:
{scraped_content}

Output only the image generation prompt."""
    response = model.generate_content(prompt)
    return response.text.strip()

# 4. Filename Generator
def generate_filename(scraped_content):
    print("Generating Filename...")
    model = genai.GenerativeModel('gemini-1.5-flash')
    prompt = f"""Generate a short snake_case campaign name based on the website content.

Examples:
tech_product_launch
fashion_brand_campaign
fitness_marketing_ad

Website Content:
{scraped_content[:1000]}

Output only the filename."""
    response = model.generate_content(prompt)
    filename = response.text.strip().replace(" ", "_").lower()
    # Remove any invalid characters
    filename = "".join(c for c in filename if c.isalnum() or c == '_')
    return filename

# 5. Image Generator API
def generate_image(prompt):
    print("Generating Image with DALL-E 3...")
    if not openai_client:
        raise ValueError("OpenAI client not initialized. Check your API key.")
        
    response = openai_client.images.generate(
        model="dall-e-3",
        prompt=prompt,
        n=1,
        size="1024x1024"
    )
    return response.data[0].url

# 6 & 7. Save Files
def save_files(image_url, caption, filename):
    print(f"Saving files as {filename}.png and {filename}.txt ...")
    
    # Save Image
    img_data = requests.get(image_url).content
    with open(f"{filename}.png", 'wb') as handler:
        handler.write(img_data)
    
    # Save Caption
    with open(f"{filename}.txt", 'w', encoding="utf-8") as handler:
        handler.write(caption)
        
    print(f"Files saved successfully in the current directory.")

def main():
    url = input("Enter the URL to process: ")
    try:
        content = scrape_url(url)
        
        # Truncate content if too long for prompt to save tokens (Gemini flash context is large, but good practice)
        content_snippet = content[:10000] 
        
        caption = generate_caption(content_snippet)
        print(f"\n--- GENERATED CAPTION ---\n{caption}\n-------------------------\n")
        
        image_prompt = generate_image_prompt(content_snippet)
        print(f"\n--- IMAGE PROMPT ---\n{image_prompt}\n--------------------\n")
        
        filename = generate_filename(content_snippet)
        print(f"Filename base: {filename}\n")
        
        image_url = generate_image(image_prompt)
        
        save_files(image_url, caption, filename)
        
        print("\nPipeline completed successfully!")
        
    except Exception as e:
        print(f"\nAn error occurred: {e}")

if __name__ == "__main__":
    main()
