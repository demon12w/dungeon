from fastapi import FastAPI

from app.errors import DomainException, domain_exception_handler
from app.routes import auth, characters, dungeons, runs, actions, inventory, shop, leaderboard


def create_app() -> FastAPI:
    app = FastAPI(title="Dungeon Backend", version="0.1.0")
    app.add_exception_handler(DomainException, domain_exception_handler)

    app.include_router(auth.router)
    app.include_router(characters.router)
    app.include_router(dungeons.router)
    app.include_router(runs.router)
    app.include_router(actions.router)
    app.include_router(inventory.router)
    app.include_router(shop.router)
    app.include_router(leaderboard.router)

    return app


app = create_app()
