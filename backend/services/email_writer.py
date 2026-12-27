from backend.schemas import Reply


def write(model, name, title, analysis):
    quote = next((r["quote"] for r in analysis["items"] if r["quote"]), None)
    if hasattr(model, "generate"):
        return model.generate(
            "reply", {"name": name, "job": title, "experience": quote}, Reply
        )
    return Reply(
        subject=f"已收到你对{title}岗位的申请",
        body=f"{name}，你好！\n\n感谢你申请 VAUX 的{title}岗位。我们已收到你的简历，招聘团队会结合岗位要求阅读你的申请材料。如需补充信息，我们会通过邮件与你联系。\n\n祝好，\nVAUX 招聘团队",
    )
