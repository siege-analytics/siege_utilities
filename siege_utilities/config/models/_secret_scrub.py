"""Keep plaintext secrets out of pydantic ``ValidationError`` output.

``hide_input_in_errors`` only suppresses the offending value in ``str()`` and
``repr()`` of a ``ValidationError``; it does **not** remove it from
``ValidationError.errors()`` or ``.json()``, both of which carry each error's
``input`` by default (#2523, follow-up to #1552/#1911/#2522). When a secret
field is supplied as a raw ``str`` and then rejected — by a length constraint,
a pattern, or a field validator — pydantic-core records that raw plaintext as
the error ``input``, so ``.errors()``/``.json()`` leak the password/token even
though ``str()``/``repr()`` are clean.

The fix works at the field boundary: the recorded ``input`` is whatever value
reaches field validation, so if a raw ``str`` for a ``SecretStr`` field is
wrapped into a ``SecretStr`` *before* that boundary, the recorded ``input`` is
the masked ``SecretStr('**********')`` instead of the plaintext. The wrapping
happens in a ``model_validator(mode='before')`` (construction and model-level
re-validation) and in ``__setattr__`` (per-field assignment under
``validate_assignment``); neither raises, so neither introduces a new error
that would capture the whole input mapping. ``DatabaseConnection`` already
solves this per-field (its stored password carries no length/strength policy,
so no rejection path echoes a real secret — #1490/#1911) and is intentionally
left on that path.
"""

from typing import Union, get_args, get_origin

from pydantic import BaseModel, SecretStr, ValidationInfo, model_validator

__all__ = ["SecretScrubModel"]


def _is_secret_annotation(annotation) -> bool:
    """True if a field annotation is ``SecretStr`` or ``Optional[SecretStr]``."""
    if annotation is SecretStr:
        return True
    if get_origin(annotation) is Union:
        return any(_is_secret_annotation(arg) for arg in get_args(annotation))
    return False


def _as_secret(value):
    """Wrap a raw ``str``/``bytes`` secret into ``SecretStr``; pass others through.

    A value already wrapped (``SecretStr``) or of any other type is returned
    unchanged so pydantic coercion and type errors behave exactly as before;
    only the plaintext-echo path is closed.
    """
    if isinstance(value, str):
        return SecretStr(value)
    if isinstance(value, (bytes, bytearray)):
        return SecretStr(bytes(value).decode("utf-8", "surrogatepass"))
    return value


class SecretScrubModel(BaseModel):
    """Base model that masks secret-field inputs in ``ValidationError`` output.

    Subclasses gain the protection automatically: the set of secret fields is
    computed from the resolved model fields once per subclass. A model with no
    ``SecretStr`` fields is unaffected (the wrapping is a no-op).
    """

    __secret_fields__: tuple[str, ...] = ()

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        cls.__secret_fields__ = tuple(
            name for name, field in cls.model_fields.items()
            if _is_secret_annotation(field.annotation)
        )

    @model_validator(mode="before")
    @classmethod
    def _wrap_secret_inputs(cls, data, info: ValidationInfo):
        """Wrap raw secret values before per-field validation records ``input``.

        Only a mapping input in **python** mode is handled; pydantic passes
        other shapes (an already-built instance, keyword construction) straight
        through. JSON-mode validation (``model_validate_json``) is deliberately
        left untouched: a ``SecretStr`` field rejects a ``SecretStr`` *object*
        in JSON mode ("Input should be a valid string"), and a JSON payload
        already arrives as plain strings a caller holds — so wrapping there
        would break round-trip reloads without closing a new vector. This
        validator never raises, so it never captures the whole input mapping in
        an error.
        """
        if isinstance(data, dict) and cls.__secret_fields__ and info.mode == "python":
            wrapped = dict(data)
            for name in cls.__secret_fields__:
                if name in wrapped:
                    wrapped[name] = _as_secret(wrapped[name])
            return wrapped
        return data

    def __setattr__(self, name: str, value) -> None:
        """Wrap a raw secret assignment so a rejected assignment cannot echo it.

        Under ``validate_assignment`` the assigned value reaches field
        validation directly (the model-level wrapper does not run per field),
        so the same wrapping is applied here for secret fields.
        """
        if name in type(self).__secret_fields__:
            value = _as_secret(value)
        super().__setattr__(name, value)
