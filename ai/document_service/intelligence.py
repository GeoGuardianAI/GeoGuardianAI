import re
from typing import Dict, Any, List

class DocumentIntelligenceAgent:
    @staticmethod
    def extract_metadata_and_entities(text: str) -> Dict[str, Any]:
        """
        Analyzes the text of a document to extract structured metadata and entities.
        """
        metadata = {
            "disaster_type": "Unknown",
            "state": "Unknown",
            "district": "Unknown",
            "organization": "Unknown",
            "version": "Unknown",
            "date": "Unknown",
            "pages": "Unknown"
        }
        
        # Entity extraction
        entities = {
            "hospitals": [],
            "roads": [],
            "bridges": [],
            "sensors": [],
            "shelters": []
        }
        
        # Detect Disaster Type
        text_lower = text.lower()
        if "flood" in text_lower or "inundation" in text_lower or "river" in text_lower:
            metadata["disaster_type"] = "Flood"
        elif "fire" in text_lower or "wildfire" in text_lower or "forest" in text_lower:
            metadata["disaster_type"] = "Wildfire"
        elif "earthquake" in text_lower or "seismic" in text_lower or "tremor" in text_lower:
            metadata["disaster_type"] = "Earthquake"
            
        # Detect Geography (e.g., Pune, Maharashtra)
        state_match = re.search(r'\b(Maharashtra|California|Texas|Goa|Karnataka)\b', text, re.IGNORECASE)
        if state_match:
            metadata["state"] = state_match.group(1).title()
            
        district_match = re.search(r'\b(Pune|Mumbai|Thane|Satara|San Diego|Austin|Houston)\b', text, re.IGNORECASE)
        if district_match:
            metadata["district"] = district_match.group(1).title()
            
        # Extract Version
        ver_match = re.search(r'v(?:ersion)?\s*(\d+\.\d+)', text, re.IGNORECASE)
        if ver_match:
            metadata["version"] = ver_match.group(1)
            
        # Extract Date
        date_match = re.search(r'\b\d{4}-\d{2}-\d{2}\b|\b\d{2}/\d{2}/\d{4}\b', text)
        if date_match:
            metadata["date"] = date_match.group(0)

        # Extract entities using pattern matching
        # Hospitals
        hosp_matches = re.findall(
            r'\b([^\x00-\x1f\x7f-\x9f,;.!?]+Hospital|[^\x00-\x1f\x7f-\x9f,;.!?]+Medical\s+Center)\b',
            text,
            re.IGNORECASE,
        )
        for h in hosp_matches:
            h_clean = h.strip()
            if h_clean and len(h_clean) < 40 and h_clean.casefold() not in {
                entity.casefold() for entity in entities["hospitals"]
            }:
                entities["hospitals"].append(h_clean)
                
        # Roads
        road_matches = re.findall(r'\b(Highway\s+\d+|Route\s+\d+|State\s+Highway\s+\d+|NH\d+|Expressway)\b', text, re.IGNORECASE)
        for r in road_matches:
            r_clean = r.strip().title()
            if r_clean and r_clean.casefold() not in {
                entity.casefold() for entity in entities["roads"]
            }:
                entities["roads"].append(r_clean)
                
        # Bridges
        bridge_matches = re.findall(
            r'\b([^\x00-\x1f\x7f-\x9f,;.!?]+Bridge)\b',
            text,
            re.IGNORECASE,
        )
        for b in bridge_matches:
            b_clean = b.strip()
            if (
                b_clean
                and len(b_clean) < 40
                and b_clean.casefold() not in {
                    entity.casefold() for entity in entities["bridges"]
                }
                and "road" not in b_clean.casefold()
            ):
                entities["bridges"].append(b_clean)
                
        # Shelters
        shelter_matches = re.findall(
            r'\b([^\x00-\x1f\x7f-\x9f,;.!?]+Shelter|[^\x00-\x1f\x7f-\x9f,;.!?]+Community\s+Center)\b',
            text,
            re.IGNORECASE,
        )
        for s in shelter_matches:
            s_clean = s.strip()
            if s_clean and len(s_clean) < 40 and s_clean.casefold() not in {
                entity.casefold() for entity in entities["shelters"]
            }:
                entities["shelters"].append(s_clean)

        return {
            "metadata": metadata,
            "entities": entities
        }
