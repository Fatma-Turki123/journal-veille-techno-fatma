import logging
import os
import sqlite3
from functools import wraps
from pathlib import Path
from typing import Any, Callable
from google import genai
from google.genai import types

DB_PATH = Path(__file__).with_name("travel_agent.db")

# 1. Configure logging to trace tool calls, approvals, and errors
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("travel_agent")


def init_db(db_path: Path = DB_PATH) -> None:
    """Create SQLite tables and seed sample destinations if not already present."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS destinations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city TEXT UNIQUE NOT NULL,
                country TEXT NOT NULL,
                avg_daily_cost_usd REAL NOT NULL,
                highlights TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS saved_trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city TEXT NOT NULL,
                days INTEGER NOT NULL,
                daily_cost_usd REAL NOT NULL,
                total_usd REAL NOT NULL,
                notes TEXT
            )
            """
        )
        seed_rows = [
            ("Tunis", "Tunisia", 85.0, "Medina of Tunis, Carthage ruins, Sidi Bou Said"),
            ("Mornag", "Tunisia", 60.0, "Vineyards, Jebel Ressas hiking, local countryside"),
            ("Paris", "France", 165.0, "Louvre Museum, Seine river walk, Montmartre"),
            ("Tokyo", "Japan", 140.0, "Asakusa temples, Tsukiji market, Shibuya"),
        ]
        conn.executemany(
            """
            INSERT OR IGNORE INTO destinations (city, country, avg_daily_cost_usd, highlights)
            VALUES (?, ?, ?, ?)
            """,
            seed_rows,
        )
        conn.commit()


def log_and_guard_tool(func: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator that logs tool invocations/results and catches exceptions."""

    @wraps(func)
    def wrapper(*args, **kwargs) -> Any:
        logger.info("Tool call -> %s(args=%s, kwargs=%s)", func.__name__, args, kwargs)
        try:
            result = func(*args, **kwargs)
            logger.info("Tool result <- %s: %s", func.__name__, result)
            return result
        except Exception as exc:
            logger.exception("Tool error in %s: %s", func.__name__, exc)
            return {"status": "error", "error": f"{func.__name__} failed: {exc}"}

    return wrapper


# 2. Read & calculation tools
@log_and_guard_tool
def get_weather(city: str) -> dict:
    """Get current weather information for a city.

    Args:
        city: Name of the city, e.g. 'Tunis', 'Mornag', or 'Paris'.
    """
    if not city or not city.strip():
        raise ValueError("City name cannot be empty.")

    mock_weather = {
        "tunis": "21°C and partly cloudy",
        "mornag": "20°C and mild breeze",
        "paris": "12°C and light rain",
        "tokyo": "17°C and clear",
    }
    key = city.strip().lower()
    if key not in mock_weather:
        return {
            "city": city.strip(),
            "status": "unavailable",
            "note": "No weather data found for this city.",
        }
    return {"city": city.strip(), "status": "ok", "weather": mock_weather[key]}


@log_and_guard_tool
def search_destinations(query: str = "") -> dict:
    """Search the local SQLite destinations catalog by city, country, or keyword.

    Args:
        query: Optional search term (e.g., 'Tunisia', 'Paris', or 'ruins'). Leave blank to list all.
    """
    cleaned = query.strip()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        if cleaned:
            like = f"%{cleaned}%"
            rows = conn.execute(
                """
                SELECT city, country, avg_daily_cost_usd, highlights
                FROM destinations
                WHERE city LIKE ? OR country LIKE ? OR highlights LIKE ?
                ORDER BY city
                """,
                (like, like, like),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT city, country, avg_daily_cost_usd, highlights
                FROM destinations
                ORDER BY city
                """
            ).fetchall()

    results = [dict(row) for row in rows]
    return {"count": len(results), "destinations": results}


@log_and_guard_tool
def list_saved_trips() -> dict:
    """List trip plans currently saved in the SQLite database."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT id, city, days, daily_cost_usd, total_usd, notes
            FROM saved_trips
            ORDER BY id DESC
            """
        ).fetchall()
    trips = [dict(row) for row in rows]
    return {"count": len(trips), "saved_trips": trips}


@log_and_guard_tool
def calculate_trip_budget(daily_cost_usd: float, days: int) -> dict:
    """Calculate the total estimated trip cost in USD.

    Args:
        daily_cost_usd: Estimated daily cost in USD (must be 0 or greater).
        days: Duration of the trip in days (must be at least 1).
    """
    if daily_cost_usd < 0:
        raise ValueError("daily_cost_usd cannot be negative.")
    if days < 1:
        raise ValueError("days must be at least 1.")

    total_usd = round(daily_cost_usd * days, 2)
    return {
        "days": days,
        "daily_cost_usd": daily_cost_usd,
        "total_usd": total_usd,
    }


# 3. Human-in-the-loop write tool
@log_and_guard_tool
def save_trip_plan(
    city: str,
    days: int,
    daily_cost_usd: float,
    notes: str = "",
) -> dict:
    """Save a confirmed trip plan into the SQLite database after user approval.

    Args:
        city: Destination city name.
        days: Number of trip days (must be at least 1).
        daily_cost_usd: Daily budget in USD (must be 0 or greater).
        notes: Optional trip notes or itinerary summary.
    """
    if not city or not city.strip():
        raise ValueError("City name cannot be empty.")
    if days < 1:
        raise ValueError("days must be at least 1.")
    if daily_cost_usd < 0:
        raise ValueError("daily_cost_usd cannot be negative.")

    clean_city = city.strip()
    total_usd = round(daily_cost_usd * days, 2)

    print("\n--- HUMAN-IN-THE-LOOP APPROVAL REQUIRED ---")
    print(f"Action : Insert into SQLite 'saved_trips'")
    print(f"City   : {clean_city}")
    print(f"Days   : {days}")
    print(f"Daily  : ${daily_cost_usd:.2f} USD")
    print(f"Total  : ${total_usd:.2f} USD")
    if notes:
        print(f"Notes  : {notes}")
    print("------------------------------------------")

    while True:
        choice = input("Approve saving this trip to SQLite? (y/n): ").strip().lower()
        if choice in {"y", "yes"}:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO saved_trips (city, days, daily_cost_usd, total_usd, notes)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (clean_city, days, daily_cost_usd, total_usd, notes.strip()),
                )
                conn.commit()
                trip_id = cursor.lastrowid
            logger.info("Human APPROVED save_trip_plan (trip_id=%s)", trip_id)
            return {
                "status": "saved",
                "trip_id": trip_id,
                "city": clean_city,
                "days": days,
                "total_usd": total_usd,
            }
        if choice in {"n", "no"}:
            logger.info("Human REJECTED save_trip_plan for city=%s", clean_city)
            return {
                "status": "cancelled_by_user",
                "message": "User declined saving the trip plan to the database.",
            }
        print("Please enter 'y' or 'n'.")


def create_agent_chat() -> genai.chats.Chat:
    """Initialize Gemini client and return a multi-turn chat session."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("Please set the GEMINI_API_KEY environment variable.")

    init_db()
    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        system_instruction=(
            "You are a helpful travel planning agent with SQLite memory and multi-turn chat history. "
            "Use search_destinations to look up city costs and highlights, get_weather for weather, "
            "calculate_trip_budget for math, list_saved_trips to check saved plans, and "
            "save_trip_plan only when the user wants to store/save a trip plan. "
            "If a tool reports an error or user cancellation, explain clearly and offer next steps."
        ),
        tools=[
            get_weather,
            search_destinations,
            list_saved_trips,
            calculate_trip_budget,
            save_trip_plan,
        ],
        temperature=0.2,
    )
    return client.chats.create(model="gemini-2.5-flash", config=config)


def send_message_safely(chat: genai.chats.Chat, user_message: str) -> str:
    """Send a user message while catching unexpected API or runtime errors."""
    try:
        response = chat.send_message(user_message)
        return response.text or "No response text was returned."
    except Exception as exc:
        logger.exception("Chat turn failed: %s", exc)
        return (
            "Something went wrong while running the agent turn. "
            "Please check your GEMINI_API_KEY and network connection, then try again."
        )


def run_cli_loop() -> None:
    """Run an interactive CLI session with multi-turn memory."""
    chat = create_agent_chat()
    print(f"Travel Agent started (SQLite DB: {DB_PATH.name}). Type 'exit' or 'quit' to stop.\n")

    while True:
        try:
            user_input = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nExiting.")
            break

        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            print("Goodbye!")
            break

        reply = send_message_safely(chat, user_input)
        print(f"\nAgent: {reply}\n")


if __name__ == "__main__":
    run_cli_loop()