import re

# ── Anonymization Regex Patterns ─────────────────────────

# Mask email addresses
EMAIL_PATTERN = re.compile(r'[\w\.-]+@[\w\.-]+\.\w+')

# Mask common API key formats (simplified)
API_KEY_PATTERN = re.compile(r'(?i)(api[_-]?key|secret|token|auth|password|pwd)["\s:]+([a-zA-Z0-9_\-\.]{12,})')

# Mask IPv4 addresses
IP_PATTERN = re.compile(r'\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b')

def anonymize_text(text: str) -> str:
    """
    Anonymize sensitive information in a string.
    """
    if not text:
        return text
        
    # Mask emails
    text = EMAIL_PATTERN.sub('[EMAIL_MASKED]', text)
    
    # Mask IPs
    text = IP_PATTERN.sub('[IP_MASKED]', text)
    
    # Mask API keys/Secrets
    def mask_secret(match):
        prefix = match.group(1)
        return f'{prefix} [SECRET_MASKED]'
    
    text = API_KEY_PATTERN.sub(mask_secret, text)
    
    return text

def anonymize_metadata(metadata: dict) -> dict:
    """
    Recursively anonymize sensitive information in a dictionary.
    """
    if not metadata:
        return metadata
        
    new_metadata = {}
    for key, value in metadata.items():
        if isinstance(value, str):
            new_metadata[key] = anonymize_text(value)
        elif isinstance(value, dict):
            new_metadata[key] = anonymize_metadata(value)
        elif isinstance(value, list):
            new_metadata[key] = [
                anonymize_metadata(v) if isinstance(v, dict) else (anonymize_text(v) if isinstance(v, str) else v)
                for v in value
            ]
        else:
            new_metadata[key] = value
            
    return new_metadata
