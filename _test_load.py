"""Temporary script to test cog loading."""
import asyncio
import importlib
import os
import sys
import traceback

os.environ.setdefault("PYTHONIOENCODING", "utf-8")

async def test_imports():
    errors = []
    cogs_dir = os.path.join(os.path.dirname(__file__), "cogs")
    for filename in sorted(os.listdir(cogs_dir)):
        if not filename.endswith(".py") or filename.startswith("__"):
            continue
        mod = f"cogs.{filename[:-3]}"
        try:
            importlib.import_module(mod)
            print(f"OK import: {mod}")
        except Exception as e:
            print(f"FAIL import: {mod}: {e}")
            errors.append((mod, e))
            traceback.print_exc()
    return errors

async def test_load():
    from core.bot import bot, load_all_cogs
    await load_all_cogs()
    print("load_all_cogs OK")

if __name__ == "__main__":
    errs = asyncio.run(test_imports())
    print(f"\nImport errors: {len(errs)}")
    if not errs:
        try:
            asyncio.run(test_load())
        except Exception as e:
            print(f"load_all_cogs FAILED: {e}")
            traceback.print_exc()
