{% extends "notifications/mail/base_email.tpl" %}
{% load i18n %}
{% load navigation_tags %}
{% load display_tags %}

{% block description %}
{% endblock %}

{% block content %}
    {% autoescape on %}
        <p>
            User <b>{{ requested_by }}</b> has requested a retest.
        </p>

        <p>Please contact the requester to coordinate the retest.</p>

        <p><b>Assigned hackers:</b></p>
        <ul>
            {% for hacker in hackers %}
                <li>{{ hacker.get_full_name }}</li>
            {% endfor %}
        </ul>
    {% endautoescape %}
{% endblock %}
