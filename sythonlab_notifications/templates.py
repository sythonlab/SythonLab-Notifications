"""HTML email templates (Jinja2, optional: pip install "sythonlab-notifications[templates]")."""
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Tuple, Union

from .errors import EmailError

# What renders an email by name: a function (name, context) -> (subject, html, text), or an object with that `render`.
# html and text may be None (not both); text may also be left out of the tuple: (subject, html)
RenderFunction = Callable[[str, Mapping[str, Any]], Union[Tuple[str, Optional[str]], Tuple[str, Optional[str], Optional[str]]]]


def render_with(renderer: Any, name: str, context: Optional[Mapping[str, Any]]) -> Tuple[str, Optional[str], Optional[str]]:
    """(subject, html, text) of the template `name` rendered by `renderer` (a function or an object with `render`)."""
    function = getattr(renderer, 'render', renderer)
    if not callable(function):
        raise EmailError('renderer must be a function or an object with a render(name, context) method')
    result = function(name, dict(context or {}))
    if not isinstance(result, (tuple, list)) or len(result) not in (2, 3):
        raise EmailError('A renderer must return (subject, html, text) or (subject, html)')
    subject, html, text = (tuple(result) + (None,))[:3]
    if not subject:
        raise EmailError(f'The email template {name!r} gave no subject')
    return ' '.join(str(subject).split()), html or None, text or None


class TemplateRenderer:
    """
    Renders an email from a folder of templates:

        <template_dir>/<name>/subject.txt   the subject (one line)
        <template_dir>/<name>/body.html     the HTML body
        <template_dir>/<name>/body.txt      the plain text body (optional: it is made from the HTML)

    The HTML is autoescaped; the subject and the text are not.
    """

    def __init__(self, template_dir: Union[str, Path]):
        try:
            from jinja2 import Environment, FileSystemLoader, StrictUndefined, TemplateError, select_autoescape
        except ImportError:
            raise EmailError('Templates need Jinja2: pip install "sythonlab-notifications[templates]"') from None
        self._template_error = TemplateError
        self.template_dir = Path(template_dir)
        self._env = Environment(
            loader=FileSystemLoader(str(self.template_dir)),
            autoescape=select_autoescape(['html', 'htm', 'xml']),
            # A variable the template needs and the context lacks is an error, not an empty space in the email
            undefined=StrictUndefined,
        )

    def render(self, name: str, context: Optional[Mapping[str, Any]] = None) -> Tuple[str, str, Optional[str]]:
        """(subject, html, text) of the template `name`."""
        context = dict(context or {})
        folder = self.template_dir / name
        if not folder.is_dir():
            raise EmailError(f'There is no email template {name!r} in {self.template_dir}')

        def render(file: str, required: bool) -> Optional[str]:
            if not (folder / file).is_file():
                if required:
                    raise EmailError(f'The email template {name!r} has no {file}')
                return None
            try:
                return self._env.get_template(f'{name}/{file}').render(**context)
            except self._template_error as error:
                raise EmailError(f'The email template {name}/{file} could not be rendered: {error}') from error

        subject = render('subject.txt', True)
        return ' '.join(subject.split()), render('body.html', True), render('body.txt', False)
