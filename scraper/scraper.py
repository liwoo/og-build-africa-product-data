import requests
from bs4 import BeautifulSoup
import os
import time
import json
from urllib.parse import urljoin, urlparse
import re

class OGBuildScraper:
    def __init__(self, base_url="https://www.ogbuildafrica.com"):
        self.base_url = base_url
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })
        # Retry strategy
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry
        
        retry_strategy = Retry(
            total=3,
            backoff_factor=2,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["HEAD", "GET", "OPTIONS"]
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)
        
    def get_categories_from_homepage(self):
        """Scrape all available categories from the homepage"""
        print("Fetching categories from homepage...")
        response = self.session.get(self.base_url)
        soup = BeautifulSoup(response.content, 'html.parser')
        
        categories = []
        category_links = soup.select('.content_cat_list a')
        
        for link in category_links:
            href = link.get('href', '')
            # Extract category slug from URL
            if '/product-category/' in href:
                category_slug = href.rstrip('/').split('/product-category/')[-1]
                category_name = link.get_text(strip=True)
                categories.append({
                    'slug': category_slug,
                    'name': category_name,
                    'url': urljoin(self.base_url, href)
                })
        
        print(f"Found {len(categories)} categories from homepage")
        return categories
    
    def get_categories_from_sidebar(self, page_url):
        """Extract all categories from the sidebar filter on any product page"""
        print("Fetching categories from sidebar filter...")
        try:
            response = self.session.get(page_url, timeout=30)
            response.raise_for_status()
        except requests.exceptions.RequestException as e:
            print(f"Error fetching sidebar categories: {e}")
            return []
        
        soup = BeautifulSoup(response.content, 'html.parser')
        
        categories = []
        
        # Find the category filter widget
        category_widget = soup.select_one('.widget_nest_category_filter_widget, #nest_category_filter_widget-1')
        
        if category_widget:
            # Get all category checkboxes
            category_items = category_widget.select('ul.category-filter-widget li label')
            
            for item in category_items:
                # Extract the checkbox input
                checkbox = item.find('input', {'name': 'category[]'})
                if checkbox and checkbox.get('value'):
                    category_slug = checkbox.get('value')
                    
                    # Extract category name (remove the number in <small>)
                    small_tag = item.find('small')
                    if small_tag:
                        small_tag.extract()  # Remove the small tag
                    
                    category_name = item.get_text(strip=True)
                    
                    # Construct the category URL
                    category_url = f"{self.base_url}/product-category/{category_slug}/"
                    
                    categories.append({
                        'slug': category_slug,
                        'name': category_name,
                        'url': category_url
                    })
        
        print(f"Found {len(categories)} categories from sidebar")
        return categories
    
    def get_all_categories(self):
        """Get all categories from both homepage and sidebar, merge and deduplicate"""
        # Get categories from homepage
        homepage_categories = self.get_categories_from_homepage()
        
        # Get categories from sidebar (use first homepage category to access a page with sidebar)
        sidebar_categories = []
        if homepage_categories:
            sidebar_categories = self.get_categories_from_sidebar(homepage_categories[0]['url'])
        
        # Merge and deduplicate by slug
        all_categories = {}
        
        # Add homepage categories first
        for cat in homepage_categories:
            all_categories[cat['slug']] = cat
        
        # Add sidebar categories (will override if same slug)
        for cat in sidebar_categories:
            if cat['slug'] not in all_categories:
                all_categories[cat['slug']] = cat
        
        # Convert back to list
        merged_categories = list(all_categories.values())
        
        # Sort by name for consistency
        merged_categories.sort(key=lambda x: x['name'])
        
        print(f"\n{'='*60}")
        print(f"Total unique categories found: {len(merged_categories)}")
        print(f"{'='*60}\n")
        
        return merged_categories
    
    def get_products_from_category(self, category_url, max_pages=100):
        """Get all product URLs from a category page with infinite scroll"""
        print(f"Fetching products from: {category_url}")
        product_urls = []
        page = 1
        
        while page <= max_pages:
            # Construct paginated URL
            if page == 1:
                url = category_url
            else:
                url = f"{category_url}page/{page}/"
            
            print(f"  Fetching page {page}...")
            
            try:
                response = self.session.get(url, timeout=30)
                
                # Break if page doesn't exist
                if response.status_code == 404:
                    print(f"  Reached end at page {page}")
                    break
                
                response.raise_for_status()
                    
            except requests.exceptions.RequestException as e:
                print(f"  Error fetching page {page}: {e}")
                print(f"  Retrying after 5 seconds...")
                time.sleep(5)
                continue
                
            soup = BeautifulSoup(response.content, 'html.parser')
            
            # Find product links - multiple selectors to catch different layouts
            product_links = soup.select(
                '.product-cart-wrap a.product-img-link, '
                '.product a[href*="/shop/"], '
                'a.product-link[href*="/shop/"], '
                '.product-item a[href*="/shop/"]'
            )
            
            if not product_links:
                print(f"  No more products found at page {page}")
                break
            
            # Extract unique URLs
            new_urls = 0
            for link in product_links:
                href = link.get('href', '')
                if href and href not in product_urls and '/shop/' in href:
                    product_urls.append(href)
                    new_urls += 1
            
            print(f"  Found {new_urls} new products on this page (Total: {len(product_urls)})")
            
            # If no new products found, we've hit the end
            if new_urls == 0:
                print(f"  No new products, ending pagination")
                break
            
            page += 1
            time.sleep(2)  # Be respectful to the server
        
        print(f"Total products found: {len(product_urls)}")
        return list(set(product_urls))  # Remove any duplicates
    
    def download_image(self, image_url, save_path):
        """Download an image from URL to save_path"""
        try:
            response = self.session.get(image_url, stream=True, timeout=30)
            response.raise_for_status()
            
            with open(save_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            
            print(f"  Downloaded image: {os.path.basename(save_path)}")
            return True
        except Exception as e:
            print(f"  Failed to download image: {str(e)}")
            return False
    
    def extract_product_data(self, product_url):
        """Extract product details from a product page"""
        print(f"  Scraping: {product_url}")
        
        try:
            response = self.session.get(product_url, timeout=30)
            response.raise_for_status()
        except requests.exceptions.RequestException as e:
            print(f"  Error fetching product page: {e}")
            return None
            
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # Extract product name
        product_name = soup.select_one('h1.product_title, .product-title')
        product_name = product_name.get_text(strip=True) if product_name else "Unknown"
        
        # Extract SKU
        sku = None
        sku_element = soup.select_one('.sku, [class*="sku"]')
        if sku_element:
            sku = sku_element.get_text(strip=True)
        
        # Try to find SKU in structured data
        if not sku:
            scripts = soup.find_all('script', type='application/ld+json')
            for script in scripts:
                try:
                    data = json.loads(script.string)
                    if isinstance(data, dict) and 'sku' in data:
                        sku = data['sku']
                        break
                    elif isinstance(data, dict) and '@graph' in data:
                        for item in data['@graph']:
                            if 'sku' in item:
                                sku = item['sku']
                                break
                except:
                    pass
        
        # Extract category from breadcrumbs or URL
        category = None
        breadcrumb = soup.select('.breadcrumb a, .woocommerce-breadcrumb a')
        for crumb in breadcrumb:
            if '/product-category/' in crumb.get('href', ''):
                category = crumb.get_text(strip=True)
                break
        
        # If category not found in breadcrumb, extract from URL
        if not category:
            match = re.search(r'/shop/([^/]+)/', product_url)
            if match:
                category = match.group(1).replace('-', ' ').title()
        
        # Extract product image(s)
        image_urls = []
        
        # Try multiple selectors for product images
        selectors = [
            '.woocommerce-product-gallery__image img',
            '.product-image-slider img',
            '.product-images img',
            'img.wp-post-image',
            '.product img[src]',
            'figure.woocommerce-product-gallery__wrapper img'
        ]
        
        for selector in selectors:
            images = soup.select(selector)
            for img in images:
                # Try different attributes where image URL might be stored
                img_url = (img.get('data-large_image') or 
                          img.get('data-src') or 
                          img.get('src') or 
                          img.get('srcset', '').split(',')[0].split()[0])
                
                if img_url and img_url.startswith('http'):
                    # Skip placeholder and lazy load images
                    if 'placeholder' not in img_url.lower() and 'data:image' not in img_url:
                        image_urls.append(img_url)
            
            if image_urls:
                break  # Stop if we found images
        
        # Fallback: Look in structured data
        if not image_urls:
            scripts = soup.find_all('script', type='application/ld+json')
            for script in scripts:
                try:
                    data = json.loads(script.string)
                    if isinstance(data, dict):
                        if 'image' in data:
                            img = data['image']
                            if isinstance(img, str):
                                image_urls.append(img)
                            elif isinstance(img, list):
                                image_urls.extend(img)
                        elif '@graph' in data:
                            for item in data['@graph']:
                                if 'image' in item:
                                    img = item['image']
                                    if isinstance(img, str):
                                        image_urls.append(img)
                                    elif isinstance(img, dict) and 'url' in img:
                                        image_urls.append(img['url'])
                                    elif isinstance(img, list):
                                        image_urls.extend(img)
                except:
                    pass
        
        # Remove duplicates and ensure full URLs
        image_urls = [urljoin(self.base_url, url) for url in set(image_urls)]
        
        return {
            'product_name': product_name,
            'sku': sku or "N/A",
            'category': category or "Unknown",
            'url': product_url,
            'image_urls': image_urls
        }
    
    def save_product_metadata(self, product_data, category_slug):
        """Save product metadata and images to file"""
        # Create safe directory name
        safe_name = re.sub(r'[<>:"/\\|?*]', '', product_data['product_name'])
        safe_name = safe_name.strip()[:100]  # Limit length
        
        # Create directory structure
        category_dir = os.path.join('data', category_slug)
        product_dir = os.path.join(category_dir, safe_name)
        
        # Check if product already exists
        if os.path.exists(product_dir):
            print(f"  Product already exists, skipping: {safe_name}")
            return False
        
        os.makedirs(product_dir, exist_ok=True)
        
        # Download images directly to product folder
        downloaded_images = []
        for image_url in product_data['image_urls']:
            # Extract original filename from URL
            parsed_url = urlparse(image_url)
            filename = os.path.basename(parsed_url.path)
            
            # Clean up filename if needed (remove query parameters, etc.)
            if not filename or '.' not in filename:
                filename = f"image_{len(downloaded_images) + 1}.jpg"
            
            image_path = os.path.join(product_dir, filename)
            
            # Download image
            if self.download_image(image_url, image_path):
                downloaded_images.append(filename)
            
            time.sleep(0.5)  # Delay between image downloads
        
        # Write metadata
        metadata_path = os.path.join(product_dir, 'metadata.txt')
        with open(metadata_path, 'w', encoding='utf-8') as f:
            f.write(f"product-name: {product_data['product_name']}\n")
            f.write(f"sku: {product_data['sku']}\n")
            f.write(f"category: {product_data['category']}\n")
        
        print(f"  Saved to: {product_dir}")
        print(f"  Downloaded {len(downloaded_images)} image(s)")
        return True
    
    def scrape_all(self):
        """Main scraping function"""
        # Get all categories (merged from homepage and sidebar)
        categories = self.get_all_categories()
        
        for idx, category in enumerate(categories, 1):
            print(f"\n{'='*60}")
            print(f"Processing category {idx}/{len(categories)}: {category['name']}")
            print(f"{'='*60}")
            
            # Check if category folder exists
            category_dir = os.path.join('data', category['slug'])
            if os.path.exists(category_dir):
                existing_products = set(os.listdir(category_dir))
                print(f"Category folder exists with {len(existing_products)} products")
                print(f"Will only add new products...")
            else:
                existing_products = set()
                print(f"New category - will scrape all products")
            
            # Get all products in this category
            product_urls = self.get_products_from_category(category['url'])
            
            # Scrape each product
            new_products = 0
            skipped_products = 0
            
            for prod_idx, product_url in enumerate(product_urls, 1):
                print(f"Product {prod_idx}/{len(product_urls)}")
                try:
                    product_data = self.extract_product_data(product_url)
                    if product_data:  # Check if data was successfully extracted
                        saved = self.save_product_metadata(product_data, category['slug'])
                        if saved:
                            new_products += 1
                        else:
                            skipped_products += 1
                    time.sleep(3)  # Increased delay between products
                except Exception as e:
                    print(f"  Error scraping {product_url}: {str(e)}")
                    time.sleep(5)  # Longer delay after errors
                    continue
            
            print(f"\nCompleted {category['name']}:")
            print(f"  Total products: {len(product_urls)}")
            print(f"  New products added: {new_products}")
            print(f"  Skipped (already exist): {skipped_products}")
            time.sleep(5)  # Longer pause between categories

if __name__ == "__main__":
    scraper = OGBuildScraper()
    
    # Scrapea
    scraper.scrape_all()
    
