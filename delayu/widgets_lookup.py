"""Выпадающий список с поиском: в HTML только выбранное значение, остальные грузятся запросом."""

from django import forms


class LookupSelect(forms.Select):
    """Не выводит весь queryset в <option> — страница не зависает на десятках тысяч строк."""

    def optgroups(self, name, value, attrs=None):
        field = getattr(self.choices, "field", None)
        if field is None:
            return super().optgroups(name, value, attrs)

        selected = []
        for raw in value or []:
            text = "" if raw is None else str(raw)
            if text and text != "None":
                selected.append(text)

        groups = []
        placeholder = self.create_option(
            name,
            "",
            "",
            not selected,
            0,
            subindex=None,
            attrs=attrs,
        )
        groups.append((None, [placeholder], 0))
        if not selected:
            return groups

        for obj in field.queryset.filter(pk__in=selected):
            option_value = str(field.prepare_value(obj))
            groups.append(
                (
                    None,
                    [
                        self.create_option(
                            name,
                            option_value,
                            field.label_from_instance(obj),
                            True,
                            len(groups),
                            subindex=None,
                            attrs=attrs,
                        )
                    ],
                    len(groups),
                )
            )
        return groups
