Simple Django ORM extensions to work with dataclasses and django-ninja in personal projects.
Intended to be used as git submodule

## Message bus

`django_utils.bus` publishes to the balancer's message bus (deploy.json `bus.enabled`):

```python
from django_utils.bus import apublish, publish, bus_auth_view

await apublish('drawr.game.abc', {'type': 'state_change'})  # async code
publish('drawr.main_page', {'type': 'new_game'})            # sync code

# deploy.json bus.browser.auth = "/api/bus/auth": may this browser subscribe to ?channel=?
async def allow(request, channel):
    user = await request.auser()
    return channel == f'drawr.user.{user.id}'

urlpatterns = [path('api/bus/auth', bus_auth_view(allow))]
```

`BUS_URL` and `BUS_TOKEN` come from the settings or the environment (deploy sets them). A publish
that is not answered with 204 raises `BusError`.
