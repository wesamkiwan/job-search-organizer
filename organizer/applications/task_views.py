"""Pages for tasks and follow-ups. The rules are in tasks.py."""

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from organizer.core.forms import form_errors_to_messages

from . import tasks
from .forms import TaskForm
from .models import Application, Task


def task_list(request: HttpRequest) -> HttpResponse:
    """Everything to do, by date, with a form to add a task."""
    context = {
        "groups": tasks.todo_groups(),
        "done_tasks": tasks.recently_done(),
        "form": TaskForm(),
    }
    return render(request, "applications/task_list.html", context)


@require_POST
def task_create(request: HttpRequest) -> HttpResponse:
    """Add a task (from the Tasks page or an application's page)."""
    form = TaskForm(request.POST)
    if form.is_valid():
        task = form.save()
        messages.success(request, f"Task “{task.title}” added.")
    else:
        form_errors_to_messages(request, form)
    return redirect(_next_url(request))


def task_edit(request: HttpRequest, pk: int) -> HttpResponse:
    task = get_object_or_404(Task, pk=pk)
    form = TaskForm(request.POST or None, instance=task)
    back_url = _next_url(request)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Changes saved.")
        return redirect(back_url)
    context = {"form": form, "task": task, "back_url": back_url}
    return render(request, "applications/task_form.html", context)


@require_POST
def task_done(request: HttpRequest, pk: int) -> HttpResponse:
    """Tick a task off (done=1) or open it again (done=0).

    The form says which one it wants. A "switch it over" button would undo itself when it
    is clicked twice.
    """
    tasks.set_done(get_object_or_404(Task, pk=pk), request.POST.get("done") == "1")
    return redirect(_next_url(request))


@require_POST
def task_delete(request: HttpRequest, pk: int) -> HttpResponse:
    task = get_object_or_404(Task, pk=pk)
    task.delete()
    messages.success(request, f"Task “{task.title}” deleted.")
    return redirect(_next_url(request))


@require_POST
def follow_up_done(request: HttpRequest, application_pk: int) -> HttpResponse:
    application = get_object_or_404(Application, pk=application_pk)
    if tasks.finish_follow_up(application):
        messages.success(request, "Follow-up noted on the timeline.")
    return redirect(_next_url(request))


def _next_url(request: HttpRequest) -> str:
    """The page to go back to (?next=... or a hidden field), else the Tasks page.

    Only addresses of this app: otherwise a prepared link could send you to a fake copy of
    it on another website (an "open redirect").
    """
    url = request.POST.get("next") or request.GET.get("next") or ""
    if url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return url
    return reverse("tasks:list")
