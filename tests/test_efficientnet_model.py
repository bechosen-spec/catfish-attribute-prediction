from src.model import build_prediction_model


def test_efficientnet_multitask_model_has_verified_outputs():
    model = build_prediction_model(base_weights=None)

    assert model.name == "catfish_efficientnetb0_multitask"
    assert model.output_names == [
        "class_output",
        "sl_output",
        "tl_output",
        "weight_output",
    ]
    assert [tuple(output.shape[1:]) for output in model.outputs] == [
        (3,), (1,), (1,), (1,)
    ]
