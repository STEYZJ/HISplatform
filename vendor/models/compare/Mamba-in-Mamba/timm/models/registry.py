def register_model(fn=None, **kwargs):
    def decorator(func):
        return func

    if fn is None:
        return decorator
    return fn

