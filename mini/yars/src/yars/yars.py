from __future__ import annotations
from .sessions import RandomUserAgentSession
import time
import random
import logging
import requests
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter

logger = logging.basicConfig(
    filename="YARS.log",
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)


class TooManyRequestsError(Exception):
    """Raised when Reddit responds with HTTP 429 too many requests."""


class YARS:
    __slots__ = ("headers", "session", "proxy", "timeout")

    def __init__(self, proxy=None, timeout=10, random_user_agent=True):
        self.session = RandomUserAgentSession() if random_user_agent else requests.Session()
        self.proxy = proxy
        self.timeout = timeout

        retries = Retry(
            total=5,
            backoff_factor=2,  # Exponential backoff
            status_forcelist=[429, 500, 502, 503, 504],
        )

        self.session.mount("https://", HTTPAdapter(max_retries=retries))

        if proxy:
            self.session.proxies.update({"http": proxy, "https": proxy})
    def handle_search(self,url, params, after=None, before=None):
        if after:
            params["after"] = after
        if before:
            params["before"] = before

        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            logging.info("Search request successful")
        except Exception as e:
            if response.status_code != 200:
                logging.info("Search request unsuccessful due to: %s", e)
                print(f"Failed to fetch search results: {response.status_code}")
                return []

        data = response.json()
        results = []
        for post in data["data"]["children"]:
            post_data = post["data"]
            results.append(
                {
                    "title": post_data["title"],
                    "link": f"https://www.reddit.com{post_data['permalink']}",
                    "description": post_data.get("selftext", "")[:269],
                }
            )
        logging.info("Search Results Retrned %d Results", len(results))
        return results
    def search_reddit(self, query, limit=10, after=None, before=None):
        url = "https://www.reddit.com/search.json"
        params = {"q": query, "limit": limit, "sort": "relevance", "type": "link"}
        return self.handle_search(url, params, after, before)
    def search_subreddit(self, subreddit, query, limit=10, after=None, before=None, sort="relevance"):
        url = f"https://www.reddit.com/r/{subreddit}/search.json"
        params = {"q": query, "limit": limit, "sort": "relevance", "type": "link","restrict_sr":"on"}
        return self.handle_search(url, params, after, before)

    def scrape_post_details(self, permalink, max_comments=True):
        """
        Scrape post details and comments.
        max_comments: If True, fetch maximum comments (500 limit per Reddit API)
        """
        # Add limit parameter to fetch maximum comments
        url = f"https://www.reddit.com{permalink}.json"
        if max_comments:
            url += "?limit=500"  # Reddit API limit for comments
        
        response = None

        try:
            response = self.session.get(url, timeout=self.timeout)
            response.raise_for_status()
            logging.info("Post details request successful : %s", url)
        except Exception as e:
            logging.info("Post details request unsuccessful: %s", e)
            status = getattr(response, "status_code", None)
            message = str(e)
            if status == 429 or "429" in message:
                raise TooManyRequestsError(message) from e
            if status == 403:
                raise TooManyRequestsError(f"HTTP 403: Forbidden - {message}") from e
            if status and status != 200:
                print(f"Failed to fetch post data: {status}")
            else:
                print(f"Failed to fetch post data: {e}")
            return None

        try:
            post_data = response.json()
        except Exception as e:
            logging.info("Failed to parse JSON response: %s", e)
            print(f"Failed to parse post data JSON: {e}")
            return None
            
        if not isinstance(post_data, list) or len(post_data) < 2:
            logging.info("Unexpected post data structure")
            print("Unexpected post data structure")
            return None

        main_post = post_data[0]["data"]["children"][0]["data"]
        title = main_post["title"]
        body = main_post.get("selftext", "")

        comments = self._extract_comments(post_data[1]["data"]["children"])
        logging.info("Successfully scraped post: %s with %d comments", title, len(comments))
        return {"title": title, "body": body, "comments": comments}

    def _extract_comments(self, comments):
        logging.info("Extracting comments")
        extracted_comments = []
        for comment in comments:
            if isinstance(comment, dict) and comment.get("kind") == "t1":
                comment_data = comment.get("data", {})
                extracted_comment = {
                    "author": comment_data.get("author", ""),
                    "body": comment_data.get("body", ""),
                    "score": comment_data.get("score",""),
                    "replies": [],
                }

                replies = comment_data.get("replies", "")
                if isinstance(replies, dict):
                    extracted_comment["replies"] = self._extract_comments(
                        replies.get("data", {}).get("children", [])
                    )
                extracted_comments.append(extracted_comment)
        logging.info("Successfully extracted comments")
        return extracted_comments

    def scrape_user_data(self, username, limit=10):
        logging.info("Scraping user data for %s, limit: %d", username, limit)
        base_url = f"https://www.reddit.com/user/{username}/.json"
        params = {"limit": limit, "after": None}
        all_items = []
        count = 0

        while count < limit:
            try:
                response = self.session.get(
                    base_url, params=params, timeout=self.timeout
                )
                response.raise_for_status()
                logging.info("User data request successful")
            except Exception as e:
                logging.info("User data request unsuccessful: %s", e)
                if response.status_code != 200:
                    print(
                        f"Failed to fetch data for user {username}: {response.status_code}"
                    )
                    break
            try:
                data = response.json()
            except ValueError:
                print(f"Failed to parse JSON response for user {username}.")
                break

            if "data" not in data or "children" not in data["data"]:
                print(
                    f"No 'data' or 'children' field found in response for user {username}."
                )
                logging.info("No 'data' or 'children' field found in response")
                break

            items = data["data"]["children"]
            if not items:
                print(f"No more items found for user {username}.")
                logging.info("No more items found for user")
                break

            for item in items:
                kind = item["kind"]
                item_data = item["data"]
                if kind == "t3":
                    post_url = f"https://www.reddit.com{item_data.get('permalink', '')}"
                    all_items.append(
                        {
                            "type": "post",
                            "title": item_data.get("title", ""),
                            "subreddit": item_data.get("subreddit", ""),
                            "url": post_url,
                            "created_utc": item_data.get("created_utc", ""),
                        }
                    )
                elif kind == "t1":
                    comment_url = (
                        f"https://www.reddit.com{item_data.get('permalink', '')}"
                    )
                    all_items.append(
                        {
                            "type": "comment",
                            "subreddit": item_data.get("subreddit", ""),
                            "body": item_data.get("body", ""),
                            "created_utc": item_data.get("created_utc", ""),
                            "url": comment_url,
                        }
                    )
                count += 1
                if count >= limit:
                    break

            params["after"] = data["data"].get("after")
            if not params["after"]:
                break

            time.sleep(random.uniform(1, 2))
            logging.info("Sleeping for random time before next request")

        logging.info("Successfully scraped user data for %s", username)
        return all_items

    def fetch_subreddit_posts(
        self, subreddit, limit=10, category="hot", time_filter="all"
    ):
        logging.info(
            "Fetching subreddit/user posts for %s, limit: %d, category: %s, time_filter: %s",
            subreddit,
            limit,
            category,
            time_filter,
        )
        if category not in ["hot", "top", "new", "userhot", "usertop", "usernew"]:
            raise ValueError("Category for Subredit must be either 'hot', 'top', or 'new' or for User must be 'userhot', 'usertop', or 'usernew'")

        batch_size = min(100, limit)  # Reddit max is 100 per request
        total_fetched = 0
        after = None
        all_posts = []
        consecutive_empty_responses = 0
        max_consecutive_empty = 3  # Allow 3 consecutive empty before trying fallback
        pagination_exhausted = False

        # Primary pagination loop - continue until we get the requested limit
        while total_fetched < limit:
            if category == "hot":
                url = f"https://www.reddit.com/r/{subreddit}/hot.json"
            elif category == "top":
                url = f"https://www.reddit.com/r/{subreddit}/top.json"
            elif category == "new":
                url = f"https://www.reddit.com/r/{subreddit}/new.json"
            elif category == "userhot":
                url = f"https://www.reddit.com/user/{subreddit}/submitted/hot.json"
            elif category == "usertop":
                url = f"https://www.reddit.com/user/{subreddit}/submitted/top.json"
            else:
                url = f"https://www.reddit.com/user/{subreddit}/submitted/new.json"

            params = {
                "limit": batch_size,
                "after": after,
                "raw_json": 1,
            }
            
            # Only add time filter for 'top' category
            if category == "top":
                params["t"] = time_filter

            response = None
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
                response.raise_for_status()
                logging.info("Subreddit/user posts request successful")
            except Exception as e:
                logging.info("Subreddit/user posts request unsuccessful: %s", e)
                status = getattr(response, "status_code", None)
                if status == 429:
                    raise TooManyRequestsError(f"HTTP 429: Too many requests") from e
                elif status == 403:
                    raise TooManyRequestsError(f"HTTP 403: Forbidden - IP may be blocked") from e
                elif status and status != 200:
                    print(
                        f"Failed to fetch posts for subreddit/user {subreddit}: {status}"
                    )
                break

            try:
                data = response.json()
            except Exception as e:
                logging.info("Failed to parse JSON: %s", e)
                break

            posts = data.get("data", {}).get("children", [])
            
            # Handle empty responses with smart retry
            if not posts:
                consecutive_empty_responses += 1
                logging.info("Empty response, attempt %d/%d", consecutive_empty_responses, max_consecutive_empty)
                
                # If we've had multiple empty responses in a row, pagination might be exhausted
                if consecutive_empty_responses >= max_consecutive_empty:
                    logging.info("Max consecutive empty responses reached. Pagination may be exhausted.")
                    pagination_exhausted = True
                    break
                
                # Retry with backoff before giving up
                time.sleep(random.uniform(0.3, 0.7))
                continue
            
            consecutive_empty_responses = 0  # Reset counter on successful response
            posts_added_this_batch = 0

            for post in posts:
                if total_fetched >= limit:
                    break
                    
                post_data = post.get("data", {})
                if not post_data:
                    continue
                    
                post_info = {
                    "title": post_data.get("title", ""),
                    "author": post_data.get("author", ""),
                    "permalink": post_data.get("permalink", ""),
                    "score": post_data.get("score", 0),
                    "num_comments": post_data.get("num_comments", 0),
                    "created_utc": post_data.get("created_utc", 0),
                }
                if post_data.get("post_hint") == "image" and "url" in post_data:
                    post_info["image_url"] = post_data["url"]
                elif "preview" in post_data and "images" in post_data["preview"]:
                    post_info["image_url"] = post_data["preview"]["images"][0][
                        "source"
                    ]["url"]
                if "thumbnail" in post_data and post_data["thumbnail"] not in [None, "self"]:
                    post_info["thumbnail_url"] = post_data["thumbnail"]

                all_posts.append(post_info)
                total_fetched += 1
                posts_added_this_batch += 1

            logging.info("Batch processed: %d new posts added, total: %d/%d", 
                        posts_added_this_batch, total_fetched, limit)

            # Check for pagination cursor and continue if available
            after = data.get("data", {}).get("after")
            if not after:
                logging.info("No 'after' cursor found, reached end of available posts for this category")
                pagination_exhausted = True
                break

            # If we still need more posts and have cursor, continue pagination
            if total_fetched < limit:
                time.sleep(random.uniform(0.2, 0.5))
                logging.info("Continuing pagination to fetch more posts...")

        # If pagination is exhausted but we haven't reached limit, try fallback categories
        if pagination_exhausted and total_fetched < limit and category in ["top", "hot", "new"]:
            fallback_categories = []
            if category == "top":
                fallback_categories = ["hot", "new"]
            elif category == "hot":
                fallback_categories = ["new", "top"]
            else:  # category == "new"
                fallback_categories = ["hot", "top"]
            
            for fallback_category in fallback_categories:
                if total_fetched >= limit:
                    break
                    
                logging.info("Pagination exhausted for '%s'. Trying fallback category: '%s'", 
                           category, fallback_category)
                remaining_needed = limit - total_fetched
                
                fallback_posts = self.fetch_subreddit_posts(
                    subreddit,
                    limit=remaining_needed,
                    category=fallback_category,
                    time_filter="all" if fallback_category == "top" else time_filter
                )
                
                # Add fallback posts, avoiding duplicates by permalink
                existing_permalinks = {p["permalink"] for p in all_posts}
                for post in fallback_posts:
                    if post["permalink"] not in existing_permalinks:
                        all_posts.append(post)
                        total_fetched += 1
                        if total_fetched >= limit:
                            break

        logging.info("Successfully fetched %d subreddit posts for %s (requested: %d)", 
                     len(all_posts), subreddit, limit)
        return all_posts
