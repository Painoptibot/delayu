from delayu.uzhv.lookup import premise_landmarks


def test_street_words_do_not_change_the_landmarks():
    verbose = premise_landmarks("ул. Фадеева, д. 429/3 77")
    short = premise_landmarks("ул. Фадеева 429/3 77")
    assert verbose == short == ["Фадеева", "429/3", "77"]


def test_one_landmark_is_enough():
    assert premise_landmarks("Фадеева") == ["Фадеева"]


def test_flat_prefix_is_dropped():
    assert premise_landmarks("кв. 77") == ["77"]
