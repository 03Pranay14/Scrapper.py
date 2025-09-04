"""
SEBI – Registered Alternative Investment Funds
FINAL SCRAPER - Fixed pagination loop issue
Handles pagination correctly to avoid getting stuck
"""

import re, time, pandas as pd
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.common.exceptions import NoSuchElementException, TimeoutException
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager

BASE_URL = ("https://www.sebi.gov.in/sebiweb/other/OtherAction.do"
            "?doRecognisedFpi=yes&intmId=16")
REGN_RE = re.compile(r"IN/AIF[1-3]/\d{2}-\d{2}/\d{4}")

def start_driver(headless: bool = True) -> webdriver.Chrome:
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1920,1080")
    return webdriver.Chrome(
        service=Service(ChromeDriverManager().install()),
        options=opts
    )

def extract_funds(soup: BeautifulSoup) -> list[dict]:
    """Extract all fund dictionaries from current page"""
    text = soup.get_text("\n")
    funds = []

    for m in REGN_RE.finditer(text):
        reg = m.group()
        blk = text[max(0, m.start()-1_000): m.end()+1_500]
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        
        try:
            idx = next(i for i, l in enumerate(lines) if reg in l)
        except StopIteration:
            continue

        def after(label: str) -> str:
            """Find value after a label"""
            for k in range(max(0, idx-10), min(len(lines), idx+20)):
                if k < len(lines) and lines[k].lower().strip() == label.lower():
                    if k+1 < len(lines):
                        return lines[k+1].strip()
            return ""

        # Extract name
        name = after("name")
        if not name and idx > 0:
            potential = lines[idx-1].strip()
            potential = re.sub(r"(Name|Registration No\.?)[:\-\s]*", "", potential, flags=re.I).strip()
            if potential and not REGN_RE.search(potential) and "@" not in potential:
                name = potential

        # Extract email
        email = after("e-mail") or after("email")
        if not email:
            email_match = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", blk)
            email = email_match.group() if email_match else ""

        fund = {
            'registration_no': reg,
            'name': name,
            'email': email,
            'address': after("address"),
            'correspondence_address': after("correspondence address"),
            'contact_person': after("contact person"),
            'validity': after("validity"),
            'telephone': after("telephone"),
            'fax': after("fax")
        }
        funds.append(fund)
    
    return funds

def get_page_signature(soup: BeautifulSoup) -> str:
    """Get a unique signature for the current page to detect loops"""
    reg_numbers = REGN_RE.findall(soup.get_text())
    if reg_numbers:
        # Use first and last registration numbers as signature
        return f"{reg_numbers[0]}_{reg_numbers[-1]}_{len(reg_numbers)}"
    return ""

def get_total_records(soup: BeautifulSoup) -> int:
    """Extract total record count from the page"""
    text = soup.get_text()
    pattern = re.search(r"(\d+)\s+to\s+(\d+)\s+of\s+(\d+)\s+records", text, re.I)
    if pattern:
        return int(pattern.group(3))
    return 0

def wait_for_page_change(driver: webdriver.Chrome, old_signature: str, timeout: int = 10) -> bool:
    """Wait for page to change by checking page signature"""
    start_time = time.time()
    while time.time() - start_time < timeout:
        try:
            soup = BeautifulSoup(driver.page_source, "lxml")
            new_signature = get_page_signature(soup)
            if new_signature and new_signature != old_signature:
                return True
            time.sleep(0.5)
        except:
            pass
    return False

def navigate_to_page(driver: webdriver.Chrome, page_no: int, current_signature: str) -> bool:
    """Navigate to specific page with loop detection"""
    
    print(f"       Navigating to page {page_no}...", end=" ")
    
    # Strategy 1: Click page number link
    try:
        # Look for the exact page number
        link = driver.find_element(By.LINK_TEXT, str(page_no))
        driver.execute_script("arguments[0].scrollIntoView(true);", link)
        time.sleep(0.5)
        driver.execute_script("arguments[0].click();", link)
        
        # Wait for page to change
        if wait_for_page_change(driver, current_signature, timeout=5):
            print("ok")
            return True
        else:
            print("⏳ No change detected")
    except NoSuchElementException:
        print("🔗 Link not found", end=" ")
    
    # Strategy 2: Try "Next" button approach
    try:
        next_link = driver.find_element(By.PARTIAL_LINK_TEXT, "Next")
        driver.execute_script("arguments[0].scrollIntoView(true);", next_link)
        time.sleep(0.5)
        driver.execute_script("arguments[0].click();", next_link)
        
        if wait_for_page_change(driver, current_signature, timeout=5):
            print(" (via Next)")
            return True
        else:
            print(" Next failed")
    except NoSuchElementException:
        pass
    
    # Strategy 3: Direct URL with GET parameters
    try:
        url_with_page = f"{BASE_URL}&page={page_no}"
        driver.get(url_with_page)
        time.sleep(2)
        
        soup = BeautifulSoup(driver.page_source, "lxml")
        new_signature = get_page_signature(soup)
        if new_signature != current_signature:
            print(" (via URL)")
            return True
        else:
            print(" URL failed")
    except Exception as e:
        print(f"❌ URL error: {e}")
    
    # Strategy 4: Try to find any pagination element and click
    try:
        # Look for any clickable element with the page number
        possible_links = driver.find_elements(By.XPATH, f"//*[contains(text(), '{page_no}') and (@href or @onclick)]")
        for link in possible_links:
            try:
                driver.execute_script("arguments[0].click();", link)
                if wait_for_page_change(driver, current_signature, timeout=3):
                    print(" (found alternative)")
                    return True
            except:
                continue
    except:
        pass
    
    print("All strategies failed")
    return False

def crawl_with_loop_detection() -> pd.DataFrame:
    """Crawl all pages with robust loop detection"""
    drv = start_driver(headless=True)
    all_funds = []
    seen_signatures = set()
    
    try:
        print(" Loading first page...")
        drv.get(BASE_URL)
        time.sleep(4)
        
        soup = BeautifulSoup(drv.page_source, "lxml")
        total_records = get_total_records(soup)
        
        if total_records > 0:
            print(f"Total records reported: {total_records}")
            estimated_pages = (total_records + 24) // 25
            print(f" Estimated pages: {estimated_pages}")
        else:
            print("  Could not detect total records")
            estimated_pages = 100
        
        page = 1
        consecutive_failures = 0
        max_failures = 5
        
        while page <= estimated_pages and consecutive_failures < max_failures:
            print(f"Processing page {page}...")
            
            # Get current page signature
            soup = BeautifulSoup(drv.page_source, "lxml")
            current_signature = get_page_signature(soup)
            
            # Check for loops
            if current_signature in seen_signatures:
                print(f" LOOP DETECTED! Page {page} has same content as a previous page")
                consecutive_failures += 1
                if consecutive_failures >= 3:
                    print(" Too many loops detected, stopping to avoid infinite loop")
                    break
            else:
                seen_signatures.add(current_signature)
                consecutive_failures = 0  # Reset failure count on successful new page
            
            # Extract data from current page
            batch = extract_funds(soup)
            
            if batch:
                print(f"      {len(batch)} records")
                all_funds.extend(batch)
                
                # Show sample with unique identifier
                sample = batch[0]
                sample_name = sample['name'][:25] if sample['name'] else "No name"
                sample_reg = sample['registration_no'][-4:]  # Last 4 digits for uniqueness
                print(f"      Sample: {sample_name} ({sample_reg})")
                print(f"      Total collected: {len(all_funds)}")
            else:
                print(f"       No records found")
                consecutive_failures += 1
            
            # Navigate to next page
            if page < estimated_pages:
                success = navigate_to_page(drv, page + 1, current_signature)
                if not success:
                    print(f"      Failed to navigate to page {page + 1}, stopping")
                    break
                time.sleep(1)
            
            page += 1
        
        print(f"\n Crawling completed! Pages processed: {page-1}")
        
    except Exception as e:
        print(f" Error occurred: {e}")
        import traceback
        traceback.print_exc()
    finally:
        drv.quit()
    
    # Create DataFrame and remove duplicates
    if all_funds:
        df = pd.DataFrame(all_funds)
        initial_count = len(df)
        df = df.drop_duplicates(subset="registration_no")
        final_count = len(df)
        
        print(f"Removed {initial_count - final_count} duplicate records")
        
        # Clean empty strings
        for col in df.columns:
            df[col] = df[col].astype(str).str.strip()
            df[col] = df[col].replace('', pd.NA)
            df[col] = df[col].replace('nan', pd.NA)
        
        return df
    else:
        return pd.DataFrame()

def save_results(df: pd.DataFrame, filename="sebi_aif_no_loops.csv"):
    """Save results with analysis"""
    if df.empty:
        print(" No data to save!")
        return
    
    df.to_csv(filename, index=False)
    print(f"\n Saved {len(df)} unique records to {filename}")
    
    # Stats
    print(f"\nFINAL RESULTS")
    print("=" * 50)
    
    total = len(df)
    for col in df.columns:
        non_null = df[col].notna().sum()
        percentage = (non_null / total) * 100
        print(f"{col:25}: {non_null:4}/{total} ({percentage:5.1f}%)")
    
    # Success assessment
    if total >= 1500:
        print(" EXCELLENT: Near-complete dataset!")
    elif total >= 1200:
        print(" GOOD: Substantial dataset captured")
    elif total >= 800:
        print(" FAIR: Partial dataset, but significant")
    else:
        print("POOR: Dataset appears incomplete")

def main():
    print("SEBI AIF SCRAPER - LOOP DETECTION FIXED")
    print("=" * 60)
    print("Enhanced with page signature tracking")
    print("Loop detection to prevent infinite cycles")
    print("Target: ALL unique records")
    print("=" * 60)
    
    start_time = time.time()
    df = crawl_with_loop_detection()
    
    if not df.empty:
        save_results(df)
        duration = (time.time() - start_time) / 60
        print(f"\n  Total time: {duration:.1f} minutes")
        print("SCRAPING COMPLETED!")
    else:
        print(" FAILED: No data collected")

if __name__ == "__main__":
    main()
