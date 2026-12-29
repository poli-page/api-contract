; What census.py reads in a PHP file, by capture name:
; @declared a type; @owner with its @method and @params, @field (with its @member),
; @attribute or @base;
; @symbol a function; @code with its @value (and @member), a string constant.

(class_declaration name: (name) @declared)
(interface_declaration name: (name) @declared)
(trait_declaration name: (name) @declared)
(enum_declaration name: (name) @declared)

(_ name: (name) @owner body: (declaration_list (method_declaration
  name: (name) @method parameters: (_) @params)))

((_ name: (name) @owner body: (declaration_list (method_declaration
  parameters: (formal_parameters (property_promotion_parameter
    visibility: (visibility_modifier) @visibility name: (variable_name (name) @field))))))
  (#eq? @visibility "public"))
((_ name: (name) @owner body: (declaration_list (property_declaration
  (visibility_modifier) @visibility
  (property_element name: (variable_name (name) @field))) @member))
  (#eq? @visibility "public"))

(_ name: (name) @owner [(base_clause (_) @base) (class_interface_clause (_) @base)])
(_ name: (name) @owner body: (declaration_list (use_declaration
  [(name) (qualified_name)] @base)))

(function_definition name: (name) @symbol)

; Public unless `private` or `protected`, which census.py reads in @member.
(const_declaration (const_element (name) @code [
  (string (string_content) @value)
  (encapsed_string (string_content) @value)
])) @member

; A client member that is no method and no field of an options type.
(_ name: (name) @owner body: (declaration_list (property_declaration
  (property_element name: (variable_name (name) @attribute))) @member))
(_ name: (name) @owner body: (declaration_list (const_declaration
  (const_element . (name) @attribute)) @member))
