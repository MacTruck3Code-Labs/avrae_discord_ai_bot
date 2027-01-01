"""Private Discord acknowledgements shared by gameplay and setup."""

DENIAL = "This action is unavailable in your current campaign scope."


async def private_reply(interaction, content, **kwargs):
    """Never use a channel send or public fallback, including after a failed defer."""
    try:
        if interaction.response.is_done():
            await interaction.followup.send(content, ephemeral=True, **kwargs)
        else:
            await interaction.response.send_message(content, ephemeral=True, **kwargs)
    except Exception:
        # No private data, content echo, exception text, or public retry.
        return False
    return True


async def defer_component(interaction):
    if not interaction.response.is_done():
        await interaction.response.defer(with_message=True, ephemeral=True)
