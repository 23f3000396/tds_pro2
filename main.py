import os
import subprocess
import uvicorn
import json
import asyncio
import re
from fastapi import FastAPI, HTTPException, BackgroundTasks, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import httpx
from playwright.async_api import async_playwright
import google.generativeai as genai

# --- CONFIGURATION ---
# Load these from environment variables or hardcode for testing
MY_SECRET = "supernova"
GEMINI_API_KEY = "AIzaSyCclT-2qVBFOViaMxKIetwrlPi12FMlDto"

# Configure Gemini
genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel("gemini-2.0-flash")

app = FastAPI()

# --- DATA MODELS ---
class QuizRequest(BaseModel):
    email: str
    secret: str
    url: str

# --- HELPER: CLEAN MARKDOWN CODE ---
def clean_code(code_text: str) -> str:
    """
    Gemini often returns code wrapped in ```python ... ```.
    This function strips those markers to get raw executable code.
    """
    code_text = code_text.strip()
    # Remove starting ```python or ```
    if code_text.startswith("```"):
        code_text = re.sub(r"^```(python)?", "", code_text).strip()
    # Remove ending ```
    if code_text.endswith("```"):
        code_text = re.sub(r"```$", "", code_text).strip()
    return code_text

# --- THE WORKER (Background Task) ---
async def process_quiz_task(task_url: str, email: str, secret: str):
    print(f"🚀 [Worker] Started processing for: {task_url}")
    
    try:
        # STEP 1: Scrape the Task Page (using Playwright to handle JS)
        print("🕵️ [Worker] Scraping task page...")
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.goto(task_url)
            # We get the full HTML because questions might be hidden in <script> tags
            page_content = await page.content() 
            await browser.close()

        # STEP 2: Ask Gemini to Write the Solver Script
        print("🧠 [Worker] Asking Gemini to generate code...")
        
        prompt = f"""
        You are an autonomous coding agent. 
        Your goal is to solve a data extraction or processing quiz found on a web page.
        
        Here is the HTML content of the quiz page:
        ------------------------------------------
        {page_content[:15000]}  # Truncate to avoid token limits if page is huge
        ------------------------------------------
        
        INSTRUCTIONS:
        1. Parse the HTML to understand the specific question. 
        2. Identify the SUBMISSION URL and the required JSON format for the answer.
        3. Write a standalone Python script that:
           - Solves the problem (calculates the answer).
           - Submits the answer to the submission URL via a POST request.
           - The JSON payload MUST include: "email": "{email}", "secret": "{secret}", "url": "{task_url}", and the calculated "answer".
        4. The script should use 'requests' or 'httpx'.
        5. The script MUST handle errors gracefully.
        
        OUTPUT ONLY THE RAW PYTHON CODE. NO MARKDOWN. NO EXPLANATIONS.
        """
        
        # Call Gemini
        response = model.generate_content(prompt)
        raw_code = response.text
        clean_script = clean_code(raw_code)

        # STEP 3: Save the Generated Script
        script_name = "generated_solver.py"
        with open(script_name, "w") as f:
            f.write(clean_script)
        print("💾 [Worker] Code saved to generated_solver.py")

        # STEP 4: Execute the Script
        # We pass the current environment so the script has access to API Keys if needed
        print("⚡ [Worker] Running generated script...")
        
        # Using subprocess to run the script we just wrote
        result = subprocess.run(
            ["python", script_name], 
            capture_output=True, 
            text=True,
            env=os.environ.copy() # Crucial: Pass ENV vars to subprocess
        )
        
        print("📜 [Script STDOUT]:\n", result.stdout)
        if result.stderr:
            print("⚠️ [Script STDERR]:\n", result.stderr)
            
        print(f"✅ [Worker] Task finished for {task_url}")

    except Exception as e:
        print(f"❌ [Worker] Error: {e}")

# --- API ENDPOINT ---
@app.post("/solve-quiz")
async def solve_quiz(request: QuizRequest, background_tasks: BackgroundTasks):
    """
    The Entry Point. Returns 200 OK immediately, then works in background.
    """
    print(f"📩 [API] Received request for {request.url}")

    # 1. Verify Secret
    if request.secret != MY_SECRET:
        return JSONResponse(status_code=403, content={"detail": "Invalid Secret"})

    # 2. Trigger Background Task
    background_tasks.add_task(process_quiz_task, request.url, request.email, request.secret)

    # 3. Return Immediate Success
    return {"message": "Task received. Processing started."}

@app.get("/")
def home():
    return {"status": "Running", "info": "LLM Quiz Bot"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
