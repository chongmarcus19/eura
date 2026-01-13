/**
 * FilterBar Component
 * 
 * Multi-dimensional filter controls:
 * - Gap type (dropdown/chips)
 * - Brand (multi-select)
 * - Unique/Statement pieces (toggle)
 */

import React, { useState, useEffect } from 'react';
import './FilterBar.css';

const FilterBar = ({ onFilterChange, availableGaps = [], availableBrands = [] }) => {
  const [selectedGaps, setSelectedGaps] = useState([]);
  const [selectedBrands, setSelectedBrands] = useState([]);
  const [uniqueOnly, setUniqueOnly] = useState(false);
  const [isExpanded, setIsExpanded] = useState(false);
  
  useEffect(() => {
    onFilterChange({
      gaps: selectedGaps,
      brands: selectedBrands,
      uniqueOnly
    });
  }, [selectedGaps, selectedBrands, uniqueOnly]);
  
  const handleGapToggle = (gapId) => {
    setSelectedGaps(prev => 
      prev.includes(gapId)
        ? prev.filter(id => id !== gapId)
        : [...prev, gapId]
    );
  };
  
  const handleBrandToggle = (brand) => {
    setSelectedBrands(prev => 
      prev.includes(brand)
        ? prev.filter(b => b !== brand)
        : [...prev, brand]
    );
  };
  
  const handleClearFilters = () => {
    setSelectedGaps([]);
    setSelectedBrands([]);
    setUniqueOnly(false);
  };
  
  const activeFilterCount = selectedGaps.length + selectedBrands.length + (uniqueOnly ? 1 : 0);
  
  return (
    <div className="filter-bar">
      <div className="filter-bar-header">
        <div className="filter-title">
          <span>Filters</span>
          {activeFilterCount > 0 && (
            <span className="filter-count">{activeFilterCount} active</span>
          )}
        </div>
        
        <div className="filter-actions">
          {activeFilterCount > 0 && (
            <button className="clear-filters-btn" onClick={handleClearFilters}>
              Clear all
            </button>
          )}
          <button 
            className="expand-toggle-btn"
            onClick={() => setIsExpanded(!isExpanded)}
          >
            {isExpanded ? '−' : '+'}
          </button>
        </div>
      </div>
      
      {isExpanded && (
        <div className="filter-bar-content">
          {/* Gap Filter */}
          <div className="filter-section">
            <h4 className="filter-section-title">Gap Type</h4>
            <div className="filter-chips">
              {availableGaps.map(gap => (
                <button
                  key={gap}
                  className={`filter-chip ${selectedGaps.includes(gap) ? 'active' : ''}`}
                  onClick={() => handleGapToggle(gap)}
                >
                  {formatGapName(gap)}
                </button>
              ))}
            </div>
          </div>
          
          {/* Brand Filter */}
          <div className="filter-section">
            <h4 className="filter-section-title">Brand</h4>
            <div className="filter-chips">
              {availableBrands.map(brand => (
                <button
                  key={brand}
                  className={`filter-chip ${selectedBrands.includes(brand) ? 'active' : ''}`}
                  onClick={() => handleBrandToggle(brand)}
                >
                  {brand}
                </button>
              ))}
            </div>
          </div>
          
          {/* Unique/Statement Toggle */}
          <div className="filter-section">
            <label className="filter-toggle">
              <input
                type="checkbox"
                checked={uniqueOnly}
                onChange={(e) => setUniqueOnly(e.target.checked)}
              />
              <span className="toggle-label">
                <span className="toggle-icon">✨</span>
                Show only unique/statement pieces
              </span>
            </label>
          </div>
        </div>
      )}
    </div>
  );
};

// Helper function to format gap IDs into readable names
const formatGapName = (gapId) => {
  return gapId
    .split('-')
    .map(word => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
};

export default FilterBar;
